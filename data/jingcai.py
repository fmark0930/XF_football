"""
竞彩足球数据采集模块
====================
数据源: 500彩票网 (trade.500.com / odds.500.com)

功能:
  1. 采集竞彩足球当日开售赛事列表 + 竞彩赔率
  2. 采集多时间点欧赔走势 (JSON API, 110+ 数据点)
  3. 采集亚盘/让球指数 (HTML解析)
  4. 采集伤停信息 (HTML解析)
"""
import re
import time
import logging
from datetime import datetime

import requests
from bs4 import BeautifulSoup

from config.settings import SCRAPER_USER_AGENT, SCRAPER_REQUEST_DELAY
from models.database import (
    SessionLocal, Match, OddsTrend, InjuryInfo, init_db,
)

logger = logging.getLogger(__name__)

HEADERS = {
    'User-Agent': SCRAPER_USER_AGENT,
    'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
    'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8',
    'Referer': 'https://trade.500.com/',
}


class JingcaiCollector:
    """竞彩足球数据采集器"""

    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update(HEADERS)

    # ================================================================
    #  1. 采集竞彩赛事列表
    # ================================================================

    def fetch_today_matches(self, date=None):
        """
        采集指定日期的竞彩足球开售赛事

        参数:
            date: 日期字符串 'YYYY-MM-DD'，默认今天

        返回:
            list[dict]: 赛事列表
        """
        if date is None:
            date = datetime.now().strftime('%Y-%m-%d')

        url = f'https://trade.500.com/jczq/?date={date}'
        logger.info(f"采集竞彩赛事: {url}")

        try:
            resp = self.session.get(url, timeout=30)
            resp.encoding = 'gbk'
            resp.raise_for_status()
        except requests.RequestException as e:
            logger.error(f"请求竞彩页面失败: {e}")
            return []

        soup = BeautifulSoup(resp.text, 'lxml')
        rows = soup.select('tr[data-fixtureid]')
        logger.info(f"找到 {len(rows)} 场竞彩赛事")

        matches = []
        for tr in rows:
            try:
                match = self._parse_match_row(tr, date)
                if match:
                    matches.append(match)
            except Exception as e:
                logger.warning(f"解析赛事行失败: {e}")

        return matches

    def _parse_match_row(self, tr, date):
        """解析单行赛事数据"""
        fixture_id = tr.get('data-fixtureid', '').strip()
        if not fixture_id:
            return None

        home_team = tr.get('data-homesxname', '').strip()
        away_team = tr.get('data-awaysxname', '').strip()
        if not home_team or not away_team:
            return None

        league = tr.get('data-simpleleague', '').strip()
        jc_number = tr.get('data-matchnum', '').strip()
        match_date = tr.get('data-matchdate', date).strip()
        match_time_str = tr.get('data-matchtime', '').strip()
        handicap = tr.get('data-rangqiu', '0').strip()

        # 组合比赛时间
        try:
            match_time = datetime.strptime(f"{match_date} {match_time_str}", '%Y-%m-%d %H:%M')
        except ValueError:
            match_time = datetime.strptime(date, '%Y-%m-%d')

        # 解析竞彩赔率: 胜平负 + 让球胜平负 (6个 span)
        spf_odds = [0.0, 0.0, 0.0]
        rqspf_odds = [0.0, 0.0, 0.0]
        bet_cells = tr.select('td.td-betbtn')
        for cell in bet_cells:
            spans = cell.select('span')
            for span in spans:
                odds_val = span.get_text(strip=True)
                odds_id = span.get('id', '')
                try:
                    val = float(odds_val)
                except (ValueError, TypeError):
                    continue

                if 'rq_s' in odds_id:
                    rqspf_odds[0] = val
                elif 'rq_p' in odds_id:
                    rqspf_odds[1] = val
                elif 'rq_f' in odds_id:
                    rqspf_odds[2] = val
                elif '_s' in odds_id:
                    spf_odds[0] = val
                elif '_p' in odds_id:
                    spf_odds[1] = val
                elif '_f' in odds_id:
                    spf_odds[2] = val

        # 如果没从id匹配到，尝试按顺序解析所有数字span
        all_spans = tr.select('td.td-betbtn span')
        if all(v == 0.0 for v in spf_odds) and len(all_spans) >= 3:
            odds_values = []
            for span in all_spans:
                try:
                    odds_values.append(float(span.get_text(strip=True)))
                except (ValueError, TypeError):
                    continue
            if len(odds_values) >= 6:
                spf_odds = odds_values[0:3]
                rqspf_odds = odds_values[3:6]
            elif len(odds_values) >= 3:
                spf_odds = odds_values[0:3]

        try:
            handicap_val = float(handicap)
        except (ValueError, TypeError):
            handicap_val = 0.0

        return {
            'fixture_id': fixture_id,
            'jc_number': jc_number,
            'league': league,
            'home_team': home_team,
            'away_team': away_team,
            'match_time': match_time,
            'handicap': handicap_val,
            'spf_odds': spf_odds,
            'rqspf_odds': rqspf_odds,
        }

    # ================================================================
    #  2. 采集欧赔走势 (JSON API)
    # ================================================================

    def fetch_odds_trend(self, fixture_id):
        """
        采集欧赔走势数据 (来自500.com JSON接口)

        返回格式: [[home, draw, away, return_rate, timestamp, c1, c2, c3], ...]
        共约 110+ 个时间点
        """
        url = f'https://odds.500.com/fenxi1/json/ouzhi.php?fid={fixture_id}&ctype=1'
        logger.info(f"采集欧赔走势: fixture_id={fixture_id}")

        try:
            resp = self.session.get(url, timeout=30)
            resp.encoding = 'gbk'
            resp.raise_for_status()

            data = resp.json()
            if not data or not isinstance(data, list):
                logger.warning(f"欧赔走势为空: fixture_id={fixture_id}")
                return []

            trends = []
            for item in data:
                if not isinstance(item, (list, tuple)) or len(item) < 5:
                    continue
                try:
                    home = float(item[0])
                    draw = float(item[1])
                    away = float(item[2])
                    return_rate = float(item[3])
                    timestamp = str(item[4]).strip()

                    # 解析时间: "2026-03-13 10:30:00" 或类似格式
                    recorded_at = None
                    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%Y/%m/%d %H:%M:%S'):
                        try:
                            recorded_at = datetime.strptime(timestamp, fmt)
                            break
                        except ValueError:
                            continue

                    trends.append({
                        'home_odds': home,
                        'draw_odds': draw,
                        'away_odds': away,
                        'return_rate': return_rate,
                        'recorded_at': recorded_at,
                        'change_flags': item[5:8] if len(item) >= 8 else [],
                    })
                except (ValueError, TypeError, IndexError):
                    continue

            logger.info(f"  欧赔走势: {len(trends)} 个时间点")
            return trends

        except requests.RequestException as e:
            logger.error(f"请求欧赔走势失败: {e}")
            return []
        except Exception as e:
            logger.error(f"解析欧赔走势失败: {e}")
            return []

    # ================================================================
    #  3. 采集亚盘数据 (HTML解析)
    # ================================================================

    def fetch_asian_handicap(self, fixture_id):
        """
        采集亚盘/让球指数

        返回: list[dict] 各公司亚盘数据
        """
        url = f'https://odds.500.com/fenxi/yazhi-{fixture_id}.shtml'
        logger.info(f"采集亚盘数据: fixture_id={fixture_id}")

        try:
            resp = self.session.get(url, timeout=30)
            resp.encoding = 'gbk'
            resp.raise_for_status()
        except requests.RequestException as e:
            logger.error(f"请求亚盘页面失败: {e}")
            return []

        soup = BeautifulSoup(resp.text, 'lxml')
        results = []

        # 查找亚盘数据表格
        tables = soup.select('table.ojtable, table#datatb, table.tablelist')
        if not tables:
            tables = soup.select('table')

        for table in tables:
            rows = table.select('tr')
            for row in rows:
                cells = row.select('td')
                if len(cells) < 5:
                    continue

                try:
                    # 尝试解析: 公司名 | 主队水位 | 盘口 | 客队水位 | ...
                    bookmaker = cells[0].get_text(strip=True)
                    if not bookmaker or bookmaker in ('公司', '博彩公司', ''):
                        continue

                    # 即时盘
                    home_water = self._safe_float(cells[1].get_text(strip=True))
                    handicap_text = cells[2].get_text(strip=True)
                    away_water = self._safe_float(cells[3].get_text(strip=True))

                    handicap_line = self._parse_handicap(handicap_text)

                    if home_water and away_water:
                        entry = {
                            'bookmaker': bookmaker,
                            'home_odds': home_water,
                            'handicap_line': handicap_line,
                            'away_odds': away_water,
                            'is_initial': False,
                        }

                        # 如果有初盘列 (通常是后面几列)
                        if len(cells) >= 8:
                            init_home = self._safe_float(cells[4].get_text(strip=True))
                            init_handicap_text = cells[5].get_text(strip=True)
                            init_away = self._safe_float(cells[6].get_text(strip=True))
                            if init_home and init_away:
                                entry['initial_home_odds'] = init_home
                                entry['initial_handicap_line'] = self._parse_handicap(init_handicap_text)
                                entry['initial_away_odds'] = init_away

                        results.append(entry)

                except (ValueError, IndexError):
                    continue

        logger.info(f"  亚盘数据: {len(results)} 家公司")
        return results

    # ================================================================
    #  4. 采集伤停信息 (HTML解析)
    # ================================================================

    def fetch_match_analysis(self, fixture_id):
        """
        采集比赛分析/伤停信息

        返回: dict 包含 injuries (伤停列表)
        """
        url = f'https://odds.500.com/fenxi/shuju-{fixture_id}.shtml'
        logger.info(f"采集伤停信息: fixture_id={fixture_id}")

        try:
            resp = self.session.get(url, timeout=30)
            resp.encoding = 'gbk'
            resp.raise_for_status()
        except requests.RequestException as e:
            logger.error(f"请求分析页面失败: {e}")
            return {'injuries': []}

        soup = BeautifulSoup(resp.text, 'lxml')
        injuries = []

        # 查找伤停板块 — 通常在含"伤停"文字的区块内
        injury_sections = []
        for header in soup.select('h3, h2, div.title, div.hd'):
            text = header.get_text(strip=True)
            if '伤' in text or '停' in text or '缺阵' in text:
                # 查找紧随其后的表格或列表
                sibling = header.find_next_sibling()
                while sibling:
                    if sibling.name == 'table':
                        injury_sections.append(sibling)
                        break
                    elif sibling.name == 'div' and sibling.find('table'):
                        injury_sections.append(sibling.find('table'))
                        break
                    elif sibling.name in ('h2', 'h3'):
                        break
                    sibling = sibling.find_next_sibling()

        # 同时尝试直接搜索含有伤停关键词的表格
        if not injury_sections:
            for table in soup.select('table'):
                table_text = table.get_text()
                if '伤' in table_text and ('球员' in table_text or '姓名' in table_text):
                    injury_sections.append(table)

        current_team = ''
        for table in injury_sections:
            rows = table.select('tr')
            for row in rows:
                cells = row.select('td, th')
                text = row.get_text(strip=True)

                # 检测球队名行
                if len(cells) <= 2 and text:
                    possible_team = text.replace('伤停', '').replace('信息', '').strip()
                    if possible_team and len(possible_team) < 20:
                        current_team = possible_team
                    continue

                if len(cells) < 2:
                    continue

                try:
                    player_name = cells[0].get_text(strip=True)
                    if not player_name or player_name in ('球员', '姓名', '名字'):
                        continue

                    reason = cells[1].get_text(strip=True) if len(cells) > 1 else ''
                    position = cells[2].get_text(strip=True) if len(cells) > 2 else ''

                    # 推断伤停类型
                    injury_type = 'injured'
                    if '停赛' in reason or '红牌' in reason or '累计' in reason:
                        injury_type = 'suspended'
                    elif '存疑' in reason or '待定' in reason:
                        injury_type = 'doubtful'

                    # 推断位置
                    pos_code = self._normalize_position(position)

                    injuries.append({
                        'team': current_team,
                        'player_name': player_name,
                        'injury_type': injury_type,
                        'reason': reason,
                        'position': pos_code,
                        'importance': 'main',  # 默认标记为主力，后续可细化
                    })
                except (ValueError, IndexError):
                    continue

        logger.info(f"  伤停信息: {len(injuries)} 名球员")
        return {'injuries': injuries}

    # ================================================================
    #  5. 入库: 保存到数据库
    # ================================================================

    def save_matches_to_db(self, matches, db=None):
        """
        将采集到的竞彩赛事写入 matches 表

        返回: 新增数量
        """
        close_db = db is None
        if db is None:
            db = SessionLocal()

        count = 0
        try:
            for m in matches:
                match_id = f"jc_{m['fixture_id']}"

                existing = db.query(Match).filter_by(match_id=match_id).first()
                if existing:
                    # 更新竞彩赔率等信息
                    existing.jc_number = m.get('jc_number')
                    continue

                match_obj = Match(
                    match_id=match_id,
                    league=m['league'],
                    home_team=m['home_team'],
                    away_team=m['away_team'],
                    match_time=m['match_time'],
                    jc_number=m.get('jc_number'),
                    status='upcoming',
                )
                db.add(match_obj)
                count += 1

            db.commit()
            logger.info(f"写入 {count} 场竞彩赛事")
        except Exception as e:
            db.rollback()
            logger.error(f"写入赛事失败: {e}")
        finally:
            if close_db:
                db.close()

        return count

    def save_odds_trend_to_db(self, fixture_id, trends, odds_type='european', bookmaker='avg', db=None, match_id=None):
        """
        将欧赔/亚盘走势写入 odds_trends 表

        返回: 写入数量
        """
        close_db = db is None
        if db is None:
            db = SessionLocal()

        if match_id is None:
            match_id = f"jc_{fixture_id}"
        count = 0

        try:
            # 清除该比赛该类型的旧走势 (避免重复)
            db.query(OddsTrend).filter(
                OddsTrend.fixture_id == fixture_id,
                OddsTrend.odds_type == odds_type,
                OddsTrend.bookmaker == bookmaker,
            ).delete()

            for t in trends:
                ot = OddsTrend(
                    fixture_id=fixture_id,
                    match_id=match_id,
                    bookmaker=bookmaker,
                    odds_type=odds_type,
                    home_odds=t.get('home_odds'),
                    draw_odds=t.get('draw_odds'),
                    away_odds=t.get('away_odds'),
                    handicap_line=t.get('handicap_line'),
                    return_rate=t.get('return_rate'),
                    recorded_at=t.get('recorded_at'),
                )
                db.add(ot)
                count += 1

            db.commit()
        except Exception as e:
            db.rollback()
            logger.error(f"写入赔率走势失败: {e}")
        finally:
            if close_db:
                db.close()

        return count

    def save_asian_handicap_to_db(self, fixture_id, asian_data, db=None, match_id=None):
        """将亚盘数据写入 odds_trends 表"""
        close_db = db is None
        if db is None:
            db = SessionLocal()

        if match_id is None:
            match_id = f"jc_{fixture_id}"
        count = 0

        try:
            # 清除该比赛的旧亚盘数据
            db.query(OddsTrend).filter(
                OddsTrend.fixture_id == fixture_id,
                OddsTrend.odds_type == 'asian',
            ).delete()

            now = datetime.now()
            for item in asian_data:
                # 即时盘
                ot = OddsTrend(
                    fixture_id=fixture_id,
                    match_id=match_id,
                    bookmaker=item.get('bookmaker', 'unknown'),
                    odds_type='asian',
                    home_odds=item.get('home_odds'),
                    away_odds=item.get('away_odds'),
                    handicap_line=item.get('handicap_line'),
                    recorded_at=now,
                )
                db.add(ot)
                count += 1

                # 初盘 (如果有)
                if item.get('initial_home_odds'):
                    ot_init = OddsTrend(
                        fixture_id=fixture_id,
                        match_id=match_id,
                        bookmaker=item.get('bookmaker', 'unknown'),
                        odds_type='asian_initial',
                        home_odds=item.get('initial_home_odds'),
                        away_odds=item.get('initial_away_odds'),
                        handicap_line=item.get('initial_handicap_line'),
                        recorded_at=now,
                    )
                    db.add(ot_init)
                    count += 1

            db.commit()
        except Exception as e:
            db.rollback()
            logger.error(f"写入亚盘数据失败: {e}")
        finally:
            if close_db:
                db.close()

        return count

    def save_injuries_to_db(self, fixture_id, injuries, db=None, match_id=None):
        """将伤停信息写入 injury_info 表"""
        close_db = db is None
        if db is None:
            db = SessionLocal()

        if match_id is None:
            match_id = f"jc_{fixture_id}"
        count = 0

        try:
            # 清除旧伤停数据
            db.query(InjuryInfo).filter(
                InjuryInfo.fixture_id == fixture_id,
            ).delete()

            for inj in injuries:
                info = InjuryInfo(
                    fixture_id=fixture_id,
                    match_id=match_id,
                    team=inj.get('team', ''),
                    player_name=inj.get('player_name', ''),
                    injury_type=inj.get('injury_type', 'injured'),
                    reason=inj.get('reason', ''),
                    position=inj.get('position', ''),
                    importance=inj.get('importance', 'sub'),
                )
                db.add(info)
                count += 1

            db.commit()
        except Exception as e:
            db.rollback()
            logger.error(f"写入伤停信息失败: {e}")
        finally:
            if close_db:
                db.close()

        return count

    # ================================================================
    #  6. 主流程
    # ================================================================

    def collect_all(self, date=None):
        """
        采集完整竞彩数据: 赛事列表 + 欧赔走势 + 亚盘 + 伤停

        返回: dict 统计信息
        """
        if date is None:
            date = datetime.now().strftime('%Y-%m-%d')

        stats = {
            'matches': 0,
            'odds_trends': 0,
            'asian_handicaps': 0,
            'injuries': 0,
        }

        # 1. 采集赛事列表
        matches = self.fetch_today_matches(date)
        if not matches:
            logger.warning("未找到竞彩赛事")
            return stats

        # 写入数据库（所有赛事都入库）
        stats['matches'] = self.save_matches_to_db(matches)

        # 按目标日期过滤，只对目标日期的比赛采集详细数据
        target_matches = [m for m in matches if m['match_time'].strftime('%Y-%m-%d') == date]
        logger.info(f"页面共 {len(matches)} 场赛事，目标日期 {date} 有 {len(target_matches)} 场")

        if not target_matches:
            logger.warning(f"目标日期 {date} 无竞彩赛事")
            return stats

        # 2. 逐场采集详细数据（仅目标日期）
        for i, m in enumerate(target_matches):
            fid = m['fixture_id']
            logger.info(f"[{i+1}/{len(target_matches)}] {m['home_team']} vs {m['away_team']} (fid={fid})")

            # 欧赔走势
            trends = self.fetch_odds_trend(fid)
            if trends:
                cnt = self.save_odds_trend_to_db(fid, trends)
                stats['odds_trends'] += cnt

            time.sleep(SCRAPER_REQUEST_DELAY)

            # 亚盘
            asian = self.fetch_asian_handicap(fid)
            if asian:
                cnt = self.save_asian_handicap_to_db(fid, asian)
                stats['asian_handicaps'] += cnt

            time.sleep(SCRAPER_REQUEST_DELAY)

            # 伤停
            analysis = self.fetch_match_analysis(fid)
            if analysis.get('injuries'):
                cnt = self.save_injuries_to_db(fid, analysis['injuries'])
                stats['injuries'] += cnt

            time.sleep(SCRAPER_REQUEST_DELAY)

        logger.info("=" * 50)
        logger.info("竞彩数据采集完成:")
        logger.info(f"  赛事: {stats['matches']} 场 (共 {len(target_matches)} 场)")
        logger.info(f"  欧赔走势: {stats['odds_trends']} 条")
        logger.info(f"  亚盘数据: {stats['asian_handicaps']} 条")
        logger.info(f"  伤停信息: {stats['injuries']} 人")
        logger.info("=" * 50)

        return stats

    # ================================================================
    #  7. 胜负彩(选14场)采集
    # ================================================================

    def fetch_sfc_matches(self, expect=None):
        """
        采集胜负彩(14场)赛事列表

        参数:
            expect: 期号字符串, 如 '26044'，默认当前期

        返回:
            dict: {'issue': '26044', 'matches': [...]}
        """
        url = 'https://trade.500.com/sfc/'
        if expect:
            url += f'?expect={expect}'
        logger.info(f"采集胜负彩赛事: {url}")

        try:
            resp = self.session.get(url, timeout=30)
            resp.encoding = 'gbk'
            resp.raise_for_status()
        except requests.RequestException as e:
            logger.error(f"请求胜负彩页面失败: {e}")
            return {'issue': '', 'matches': []}

        soup = BeautifulSoup(resp.text, 'lxml')

        # 提取期号
        expect_input = soup.select_one('input#expect')
        issue = expect_input.get('value', '') if expect_input else ''
        if not issue:
            logger.warning("未找到胜负彩期号")
            return {'issue': '', 'matches': []}

        # 解析14场比赛
        rows = soup.select('tr.bet-tb-tr')
        logger.info(f"胜负彩第{issue}期: 找到 {len(rows)} 场比赛")

        # 提取截止时间中的年份信息（用于拼接完整日期）
        buy_end_input = soup.select_one('input#buyendtime')
        if buy_end_input:
            buy_end_str = buy_end_input.get('value', '')
            try:
                buy_end_year = datetime.strptime(buy_end_str, '%Y-%m-%d %H:%M:%S').year
            except ValueError:
                buy_end_year = datetime.now().year
        else:
            buy_end_year = datetime.now().year

        matches = []
        for tr in rows:
            try:
                match = self._parse_sfc_row(tr, buy_end_year)
                if match:
                    matches.append(match)
            except Exception as e:
                logger.warning(f"解析胜负彩行失败: {e}")

        return {'issue': issue, 'matches': matches}

    def _parse_sfc_row(self, tr, year):
        """解析胜负彩单行比赛数据"""
        cid = tr.get('data-cid', '').strip()
        if not cid:
            return None

        # 联赛
        evt_a = tr.select_one('td.td-evt a')
        league = evt_a.get_text(strip=True) if evt_a else ''

        # 比赛时间 (格式: "03-18 01:45")
        endtime_td = tr.select_one('td.td-endtime')
        time_str = endtime_td.get_text(strip=True) if endtime_td else ''
        try:
            match_time = datetime.strptime(f"{year}-{time_str}", '%Y-%m-%d %H:%M')
        except ValueError:
            match_time = datetime.now()

        # 主队 / 客队
        home_a = tr.select_one('td.td-team span.team-l a.team-l')
        away_a = tr.select_one('td.td-team span.team-r a.team-r')
        home_team = home_a.get_text(strip=True) if home_a else ''
        away_team = away_a.get_text(strip=True) if away_a else ''
        if not home_team or not away_team:
            return None

        # fixture_id: 从分析链接提取 (如 shuju-1390882.shtml → 1390882)
        fixture_id = ''
        data_links = tr.select('td.td-data a')
        for a in data_links:
            href = a.get('href', '')
            match_fid = re.search(r'-(\d+)\.shtml', href)
            if match_fid:
                fixture_id = match_fid.group(1)
                break

        if not fixture_id:
            return None

        # 百家平均赔率 (data-bjpl="1.50,5.07,5.14")
        bjpl = tr.get('data-bjpl', '')
        avg_odds = [0.0, 0.0, 0.0]
        if bjpl:
            parts = bjpl.split(',')
            if len(parts) == 3:
                try:
                    avg_odds = [float(p) for p in parts]
                except ValueError:
                    pass

        # 平均概率 (data-pjgl="62.98,18.63,18.38")
        pjgl = tr.get('data-pjgl', '')
        avg_prob = [0.0, 0.0, 0.0]
        if pjgl:
            parts = pjgl.split(',')
            if len(parts) == 3:
                try:
                    avg_prob = [float(p) for p in parts]
                except ValueError:
                    pass

        # 亚盘 (data-asian="1.02,一球/球半,0.82")
        asian_str = tr.get('data-asian', '')
        asian_data = {'home_odds': 0.0, 'handicap': '', 'away_odds': 0.0}
        if asian_str:
            parts = asian_str.split(',')
            if len(parts) == 3:
                asian_data = {
                    'home_odds': self._safe_float(parts[0]) or 0.0,
                    'handicap': parts[1],
                    'away_odds': self._safe_float(parts[2]) or 0.0,
                }

        return {
            'cid': int(cid),
            'fixture_id': fixture_id,
            'league': league,
            'home_team': home_team,
            'away_team': away_team,
            'match_time': match_time,
            'avg_odds': avg_odds,
            'avg_prob': avg_prob,
            'asian': asian_data,
        }

    def save_sfc_matches_to_db(self, issue, matches, db=None):
        """
        将胜负彩赛事写入 matches 表

        返回: 新增数量
        """
        close_db = db is None
        if db is None:
            db = SessionLocal()

        count = 0
        try:
            for m in matches:
                match_id = f"sfc_{m['fixture_id']}"

                existing = db.query(Match).filter_by(match_id=match_id).first()
                if existing:
                    # 更新期号（同一fixture可能跨期）
                    existing.issue_number = issue
                    continue

                match_obj = Match(
                    match_id=match_id,
                    league=m['league'],
                    home_team=m['home_team'],
                    away_team=m['away_team'],
                    match_time=m['match_time'],
                    status='upcoming',
                    game_type='sfc',
                    issue_number=issue,
                )
                db.add(match_obj)
                count += 1

            db.commit()
            logger.info(f"写入 {count} 场胜负彩赛事 (第{issue}期)")
        except Exception as e:
            db.rollback()
            logger.error(f"写入胜负彩赛事失败: {e}")
        finally:
            if close_db:
                db.close()

        return count

    def collect_sfc(self, expect=None):
        """
        采集胜负彩完整数据: 14场赛事 + 欧赔走势 + 亚盘 + 伤停

        返回: dict 统计信息
        """
        stats = {
            'issue': '',
            'matches': 0,
            'odds_trends': 0,
            'asian_handicaps': 0,
            'injuries': 0,
        }

        # 1. 采集赛事列表
        result = self.fetch_sfc_matches(expect)
        issue = result['issue']
        matches = result['matches']
        stats['issue'] = issue

        if not matches:
            logger.warning("未找到胜负彩赛事")
            return stats

        # 写入数据库
        stats['matches'] = self.save_sfc_matches_to_db(issue, matches)
        logger.info(f"胜负彩第{issue}期: 共 {len(matches)} 场比赛")

        # 2. 逐场采集详细数据
        for i, m in enumerate(matches):
            fid = m['fixture_id']
            mid = f"sfc_{fid}"
            logger.info(f"[{i+1}/{len(matches)}] 第{m['cid']}场 {m['home_team']} vs {m['away_team']} (fid={fid})")

            # 欧赔走势
            trends = self.fetch_odds_trend(fid)
            if trends:
                cnt = self.save_odds_trend_to_db(fid, trends, match_id=mid)
                stats['odds_trends'] += cnt

            time.sleep(SCRAPER_REQUEST_DELAY)

            # 亚盘
            asian = self.fetch_asian_handicap(fid)
            if asian:
                cnt = self.save_asian_handicap_to_db(fid, asian, match_id=mid)
                stats['asian_handicaps'] += cnt

            time.sleep(SCRAPER_REQUEST_DELAY)

            # 伤停
            analysis = self.fetch_match_analysis(fid)
            if analysis.get('injuries'):
                cnt = self.save_injuries_to_db(fid, analysis['injuries'], match_id=mid)
                stats['injuries'] += cnt

            time.sleep(SCRAPER_REQUEST_DELAY)

        logger.info("=" * 50)
        logger.info(f"胜负彩第{issue}期数据采集完成:")
        logger.info(f"  赛事: {len(matches)} 场")
        logger.info(f"  欧赔走势: {stats['odds_trends']} 条")
        logger.info(f"  亚盘数据: {stats['asian_handicaps']} 条")
        logger.info(f"  伤停信息: {stats['injuries']} 人")
        logger.info("=" * 50)

        return stats

    # ================================================================
    #  工具方法
    # ================================================================

    @staticmethod
    def _safe_float(text):
        """安全转换浮点数"""
        try:
            v = float(text)
            return v if 0.0 < v < 100.0 else None
        except (ValueError, TypeError):
            return None

    @staticmethod
    def _parse_handicap(text):
        """解析盘口文本为数字, 如 '受半球' -> -0.5, '半一' -> 0.75"""
        text = text.strip()

        # 直接数字
        try:
            return float(text)
        except ValueError:
            pass

        mapping = {
            '平手': 0, '0': 0,
            '平手/半球': 0.25, '平/半': 0.25,
            '半球': 0.5,
            '半球/一球': 0.75, '半/一': 0.75,
            '一球': 1.0,
            '一球/球半': 1.25, '一/球半': 1.25,
            '球半': 1.5,
            '球半/两球': 1.75, '球半/两': 1.75,
            '两球': 2.0,
            '两球/两球半': 2.25,
            '两球半': 2.5,
            '三球': 3.0,
        }

        is_negative = '受' in text
        clean = text.replace('受', '').strip()
        val = mapping.get(clean)
        if val is not None:
            return -val if is_negative else val

        # 尝试正则匹配数字
        nums = re.findall(r'[\d.]+', text)
        if nums:
            val = float(nums[0])
            return -val if is_negative else val

        return 0.0

    @staticmethod
    def _normalize_position(text):
        """标准化球员位置"""
        text = text.strip().upper()
        if '门' in text or 'GK' in text or '守门' in text:
            return 'GK'
        if '后' in text or 'DF' in text or 'CB' in text or 'LB' in text or 'RB' in text:
            return 'DF'
        if '中' in text or 'MF' in text or 'CM' in text or 'DM' in text or 'AM' in text:
            return 'MF'
        if '前' in text or 'FW' in text or 'ST' in text or 'CF' in text or 'LW' in text or 'RW' in text:
            return 'FW'
        return text[:10] if text else ''


# ==================== CLI 入口 ====================

def run_jingcai(date=None):
    """执行竞彩数据采集"""
    init_db()
    collector = JingcaiCollector()
    return collector.collect_all(date)


def run_jingcai_predict(date=None):
    """采集竞彩数据后立即预测"""
    from ml.predictor import Predictor

    init_db()
    collector = JingcaiCollector()
    stats = collector.collect_all(date)

    if stats['matches'] == 0:
        # 即使没有新增，也查询今日已有竞彩赛事
        pass

    # 查询今日竞彩赛事
    db = SessionLocal()
    try:
        if date:
            target_date = datetime.strptime(date, '%Y-%m-%d')
        else:
            target_date = datetime.now()

        day_start = target_date.replace(hour=0, minute=0, second=0, microsecond=0)
        from datetime import timedelta
        day_end = day_start + timedelta(days=1)

        jc_matches = db.query(Match).filter(
            Match.match_id.like('jc_%'),
            Match.match_time >= day_start,
            Match.match_time < day_end,
        ).order_by(Match.match_time).all()

        if not jc_matches:
            logger.warning("今日无竞彩赛事")
            return

        predictor = Predictor()
        if not predictor.is_ready:
            logger.error("预测模型未就绪，请先训练模型: python main.py train")
            return

        logger.info("=" * 60)
        logger.info(f"今日竞彩比赛预测 ({target_date.strftime('%Y-%m-%d')})")
        logger.info("=" * 60)

        for m in jc_matches:
            result = predictor.predict(
                m.match_id, m.home_team, m.away_team, m.league
            )

            jc_num = m.jc_number or ''
            logger.info(f"\n{jc_num} [{m.league}] {m.home_team} vs {m.away_team}")
            logger.info(f"  比赛时间: {m.match_time.strftime('%H:%M')}")
            logger.info(f"  主胜: {result['home_win_prob']:.2%}  "
                         f"平局: {result['draw_prob']:.2%}  "
                         f"客胜: {result['away_win_prob']:.2%}")
            logger.info(f"  推荐: {result.get('recommended_cn', result['recommended'])} "
                         f"(置信度: {result['confidence']:.2%})")

        logger.info("\n" + "=" * 60)
        logger.info("免责声明: 仅供娱乐参考，理性购彩，禁止未成年人参与。")
        logger.info("=" * 60)

    finally:
        db.close()


# ==================== 胜负彩 CLI 入口 ====================

RESULT_CN = {'home_win': '胜', 'draw': '平', 'away_win': '负'}


def run_sfc(expect=None):
    """执行胜负彩数据采集"""
    init_db()
    collector = JingcaiCollector()
    return collector.collect_sfc(expect)


def run_sfc_predict(expect=None):
    """采集胜负彩数据后预测全部14场"""
    from ml.predictor import Predictor

    init_db()
    collector = JingcaiCollector()
    stats = collector.collect_sfc(expect)
    issue = stats['issue']

    # 查询该期胜负彩赛事
    db = SessionLocal()
    try:
        sfc_matches = db.query(Match).filter(
            Match.game_type == 'sfc',
            Match.issue_number == issue,
        ).order_by(Match.match_time).all()

        if not sfc_matches:
            logger.warning(f"未找到第{issue}期胜负彩赛事")
            return

        predictor = Predictor()
        if not predictor.is_ready:
            logger.error("预测模型未就绪，请先训练模型: python main.py train")
            return

        logger.info("=" * 60)
        logger.info(f"胜负彩第{issue}期 预测结果")
        logger.info("=" * 60)

        recommendations = []

        for i, m in enumerate(sfc_matches):
            result = predictor.predict(
                m.match_id, m.home_team, m.away_team, m.league
            )

            rec_cn = RESULT_CN.get(result['recommended'], result['recommended'])
            recommendations.append(rec_cn)

            logger.info(f"\n第{i+1}场 [{m.league}] {m.home_team} vs {m.away_team}")
            logger.info(f"  比赛时间: {m.match_time.strftime('%m-%d %H:%M')}")
            logger.info(f"  胜: {result['home_win_prob']:.2%}  "
                         f"平: {result['draw_prob']:.2%}  "
                         f"负: {result['away_win_prob']:.2%}")
            logger.info(f"  推荐: {rec_cn} (置信度: {result['confidence']:.2%})")

        # 汇总推荐串
        summary = ','.join(recommendations)
        logger.info("\n" + "=" * 60)
        logger.info(f"推荐串: {summary}")
        logger.info("=" * 60)
        logger.info("免责声明: 仅供娱乐参考，理性购彩，禁止未成年人参与。")
        logger.info("=" * 60)

    finally:
        db.close()
