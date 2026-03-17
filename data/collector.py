"""
数据采集模块
支持两种模式：
1. 专业API（Sportmonks等）
2. 备选爬虫方案
"""
import time
import logging
from datetime import datetime, timedelta

import requests
from bs4 import BeautifulSoup

from config.settings import (
    SPORTMONKS_API_KEY, SPORTMONKS_BASE_URL,
    SCRAPER_USER_AGENT, SCRAPER_REQUEST_DELAY, SCRAPER_MAX_RETRIES
)
from models.database import SessionLocal, Match, Odds, HistoricalResult

logger = logging.getLogger(__name__)


class SportmonksCollector:
    """Sportmonks API 数据采集器（首选方案）"""

    def __init__(self):
        self.api_key = SPORTMONKS_API_KEY
        self.base_url = SPORTMONKS_BASE_URL
        self.session = requests.Session()
        self.session.headers.update({
            'Authorization': self.api_key,
            'Accept': 'application/json',
        })

    def _request(self, endpoint, params=None):
        """发送API请求"""
        url = f"{self.base_url}/{endpoint}"
        if params is None:
            params = {}
        try:
            resp = self.session.get(url, params=params, timeout=30)
            resp.raise_for_status()
            return resp.json()
        except requests.RequestException as e:
            logger.error(f"API请求失败: {url}, 错误: {e}")
            return None

    def fetch_today_matches(self):
        """获取当日赛事列表"""
        today = datetime.now().strftime('%Y-%m-%d')
        data = self._request('fixtures/date', params={
            'filters': f'fixtureDate:{today}',
            'include': 'participants;league',
        })
        if not data or 'data' not in data:
            logger.warning("未获取到赛事数据")
            return []
        return self._parse_matches(data['data'])

    def fetch_odds(self, match_id):
        """获取指定比赛的赔率"""
        data = self._request(f'fixtures/{match_id}', params={
            'include': 'odds',
        })
        if not data or 'data' not in data:
            return []
        return self._parse_odds(data['data'])

    def fetch_historical(self, league_id, season):
        """获取历史赛事数据"""
        data = self._request(f'fixtures', params={
            'filters': f'fixtureLeagueId:{league_id};fixtureSeason:{season}',
            'include': 'participants;scores',
        })
        if not data or 'data' not in data:
            return []
        return data['data']

    @staticmethod
    def _parse_matches(raw_data):
        """解析赛事数据"""
        matches = []
        for item in raw_data:
            participants = item.get('participants', [])
            home = next((p for p in participants if p.get('meta', {}).get('location') == 'home'), None)
            away = next((p for p in participants if p.get('meta', {}).get('location') == 'away'), None)
            if not home or not away:
                continue
            matches.append({
                'match_id': str(item['id']),
                'league': item.get('league', {}).get('name', ''),
                'league_id': str(item.get('league_id', '')),
                'home_team': home.get('name', ''),
                'away_team': away.get('name', ''),
                'match_time': item.get('starting_at', ''),
                'status': 'upcoming',
            })
        return matches

    @staticmethod
    def _parse_odds(raw_data):
        """解析赔率数据"""
        odds_list = []
        for odds_item in raw_data.get('odds', []):
            odds_list.append({
                'bookmaker': odds_item.get('bookmaker', {}).get('name', ''),
                'home_win_odds': odds_item.get('home'),
                'draw_odds': odds_item.get('draw'),
                'away_win_odds': odds_item.get('away'),
            })
        return odds_list


class WebScraperCollector:
    """爬虫数据采集器（备选方案）"""

    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update({
            'User-Agent': SCRAPER_USER_AGENT,
        })
        self.delay = SCRAPER_REQUEST_DELAY
        self.max_retries = SCRAPER_MAX_RETRIES

    def _request(self, url):
        """带重试和延时的请求"""
        for attempt in range(self.max_retries):
            try:
                time.sleep(self.delay)
                resp = self.session.get(url, timeout=30)
                resp.raise_for_status()
                return resp.text
            except requests.RequestException as e:
                logger.warning(f"请求失败 (第{attempt + 1}次): {url}, 错误: {e}")
                if attempt == self.max_retries - 1:
                    raise
        return None

    def fetch_today_matches(self):
        """
        爬取当日赛事列表
        注意：实际使用需根据目标网站结构调整解析逻辑
        """
        logger.info("爬虫采集暂未配置目标站点，请设置具体的数据源URL")
        return []

    def parse_match_page(self, html):
        """解析赛事页面（模板方法，需根据实际网站调整）"""
        soup = BeautifulSoup(html, 'lxml')
        matches = []
        # 示例解析逻辑，需根据实际网站 DOM 结构调整
        for row in soup.select('.match-row'):
            match = {
                'home_team': row.select_one('.home-team').get_text(strip=True),
                'away_team': row.select_one('.away-team').get_text(strip=True),
                'match_time': row.select_one('.match-time').get_text(strip=True),
                'league': row.select_one('.league-name').get_text(strip=True),
            }
            matches.append(match)
        return matches


class DataCollector:
    """统一数据采集入口"""

    def __init__(self, use_api=True):
        if use_api and SPORTMONKS_API_KEY:
            self.collector = SportmonksCollector()
            self.source = 'api'
        else:
            self.collector = WebScraperCollector()
            self.source = 'scraper'
        logger.info(f"数据采集器初始化完成，数据源: {self.source}")

    def collect_today_matches(self):
        """采集当日赛事并存入数据库"""
        matches_data = self.collector.fetch_today_matches()
        if not matches_data:
            logger.warning("未采集到赛事数据")
            return 0

        db = SessionLocal()
        count = 0
        try:
            for m in matches_data:
                existing = db.query(Match).filter_by(match_id=m['match_id']).first()
                if existing:
                    existing.status = m.get('status', existing.status)
                    existing.updated_at = datetime.now()
                else:
                    match = Match(
                        match_id=m['match_id'],
                        league=m['league'],
                        league_id=m.get('league_id'),
                        home_team=m['home_team'],
                        away_team=m['away_team'],
                        match_time=datetime.fromisoformat(m['match_time']) if isinstance(m['match_time'], str) else m['match_time'],
                        jc_number=m.get('jc_number'),
                        status=m.get('status', 'upcoming'),
                    )
                    db.add(match)
                    count += 1
            db.commit()
            logger.info(f"成功入库 {count} 场新赛事")
        except Exception as e:
            db.rollback()
            logger.error(f"赛事数据入库失败: {e}")
        finally:
            db.close()
        return count

    def collect_odds(self, match_id, bookmakers=None):
        """采集指定比赛的赔率数据"""
        if self.source == 'api':
            odds_data = self.collector.fetch_odds(match_id)
        else:
            odds_data = []

        if not odds_data:
            return 0

        db = SessionLocal()
        count = 0
        try:
            for o in odds_data:
                if bookmakers and o['bookmaker'] not in bookmakers:
                    continue
                odds = Odds(
                    match_id=match_id,
                    bookmaker=o['bookmaker'],
                    odds_type='spf',
                    home_win_odds=o.get('home_win_odds'),
                    draw_odds=o.get('draw_odds'),
                    away_win_odds=o.get('away_win_odds'),
                    recorded_at=datetime.now(),
                )
                db.add(odds)
                count += 1
            db.commit()
            logger.info(f"比赛 {match_id} 入库 {count} 条赔率")
        except Exception as e:
            db.rollback()
            logger.error(f"赔率数据入库失败: {e}")
        finally:
            db.close()
        return count

    def collect_match_results(self):
        """赛后采集实际比赛结果"""
        db = SessionLocal()
        try:
            # 查找已结束但未更新结果的比赛
            yesterday = datetime.now() - timedelta(days=1)
            unfinished = db.query(Match).filter(
                Match.match_time < yesterday,
                Match.result.is_(None),
                Match.status != 'finished'
            ).all()

            for match in unfinished:
                # 此处应调用 API 获取实际结果
                # result_data = self.collector.fetch_result(match.match_id)
                # match.home_score = result_data['home_score']
                # match.away_score = result_data['away_score']
                # match.result = result_data['result']
                # match.status = 'finished'
                logger.info(f"待更新比赛结果: {match.match_id}")

            db.commit()
        except Exception as e:
            db.rollback()
            logger.error(f"更新比赛结果失败: {e}")
        finally:
            db.close()
