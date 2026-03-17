"""
football-data.co.uk 真实历史数据导入工具
=========================================
数据源: https://www.football-data.co.uk/
提供英超、西甲、德甲、意甲、法甲等主流联赛历史数据，
包含比赛结果和多家博彩公司赔率。

用法:
    python main.py import_csv                 # 下载并导入默认5大联赛近5个赛季
    python main.py import_csv --leagues E0    # 只导入英超
    python main.py import_csv --seasons 2425  # 只导入24-25赛季
    python main.py import_csv --clear         # 清空旧数据后再导入
    python main.py import_csv --file data.csv # 从本地CSV文件导入
"""
import os
import io
import logging
from datetime import datetime

import pandas as pd
import requests

from models.database import SessionLocal, HistoricalResult, init_db

logger = logging.getLogger(__name__)

# ==================== 联赛代码映射 ====================
LEAGUE_MAP = {
    'E0': '英超',
    'E1': '英冠',
    'SP1': '西甲',
    'SP2': '西乙',
    'D1': '德甲',
    'D2': '德乙',
    'I1': '意甲',
    'I2': '意乙',
    'F1': '法甲',
    'F2': '法乙',
    'N1': '荷甲',
    'B1': '比甲',
    'P1': '葡超',
    'T1': '土超',
    'G1': '希超',
}

# 赛季代码 -> 赛季名称
SEASON_MAP = {
    '2526': '2025-2026',
    '2425': '2024-2025',
    '2324': '2023-2024',
    '2223': '2022-2023',
    '2122': '2021-2022',
    '2021': '2020-2021',
    '1920': '2019-2020',
    '1819': '2018-2019',
    '1718': '2017-2018',
}

# 默认导入范围：5大联赛，近6个赛季
DEFAULT_LEAGUES = ['E0', 'SP1', 'D1', 'I1', 'F1']
DEFAULT_SEASONS = ['2526', '2425', '2324', '2223', '2122', '2021']

# 博彩公司赔率列名映射 (CSV列前缀 -> 中文名)
BOOKMAKER_ODDS_COLS = {
    'B365': 'Bet365',
    'BW': 'BetWin',
    'PS': 'Pinnacle',
    'WH': '威廉希尔',
    'BF': 'Betfair',
}

BASE_URL = 'https://www.football-data.co.uk/mmz4281'


def download_csv(league_code, season_code):
    """
    从 football-data.co.uk 下载指定联赛和赛季的CSV

    返回: pandas DataFrame 或 None
    """
    url = f"{BASE_URL}/{season_code}/{league_code}.csv"
    logger.info(f"正在下载: {url}")

    try:
        resp = requests.get(url, timeout=30)
        resp.raise_for_status()

        # 处理BOM头
        content = resp.content.decode('utf-8-sig')
        df = pd.read_csv(io.StringIO(content))

        # 去掉全空行
        df = df.dropna(how='all')
        logger.info(f"  下载成功: {len(df)} 场比赛")
        return df
    except requests.RequestException as e:
        logger.error(f"  下载失败: {e}")
        return None
    except Exception as e:
        logger.error(f"  解析失败: {e}")
        return None


def load_local_csv(file_path):
    """从本地CSV文件加载数据"""
    if not os.path.exists(file_path):
        logger.error(f"文件不存在: {file_path}")
        return None

    logger.info(f"正在读取本地文件: {file_path}")
    try:
        df = pd.read_csv(file_path, encoding='utf-8-sig')
        df = df.dropna(how='all')
        logger.info(f"  读取成功: {len(df)} 行")
        return df
    except Exception as e:
        logger.error(f"  读取失败: {e}")
        return None


def parse_date(date_str):
    """解析日期，兼容多种格式"""
    if pd.isna(date_str):
        return None
    date_str = str(date_str).strip()
    for fmt in ('%d/%m/%Y', '%d/%m/%y', '%Y-%m-%d', '%Y/%m/%d'):
        try:
            return datetime.strptime(date_str, fmt)
        except ValueError:
            continue
    logger.warning(f"无法解析日期: {date_str}")
    return None


def parse_result(ftr):
    """将 H/D/A 转换为 home_win/draw/away_win"""
    mapping = {'H': 'home_win', 'D': 'draw', 'A': 'away_win'}
    return mapping.get(str(ftr).strip().upper(), None)


def safe_float(val):
    """安全转换为浮点数（赔率范围 1.0~100.0）"""
    try:
        v = float(val)
        return v if 1.0 < v < 100.0 else None
    except (ValueError, TypeError):
        return None


def safe_float_ah(val):
    """安全转换亚盘让球数（范围 -10~10）"""
    try:
        v = float(val)
        return v if -10.0 <= v <= 10.0 else None
    except (ValueError, TypeError):
        return None


def safe_int(val):
    """安全转换为整数"""
    try:
        return int(float(val))
    except (ValueError, TypeError):
        return None


def import_dataframe(df, league_code, season_code, db):
    """
    将一个 DataFrame 导入数据库

    返回: 导入的历史记录数
    """
    league_name = LEAGUE_MAP.get(league_code, league_code)
    season_name = SEASON_MAP.get(season_code, season_code)

    hist_count = 0

    for _, row in df.iterrows():
        # ---------- 解析基本字段 ----------
        home_team = str(row.get('HomeTeam', '')).strip()
        away_team = str(row.get('AwayTeam', '')).strip()
        if not home_team or not away_team or home_team == 'nan':
            continue

        match_date = parse_date(row.get('Date'))
        if not match_date:
            continue

        home_score = safe_int(row.get('FTHG'))
        away_score = safe_int(row.get('FTAG'))
        ftr = parse_result(row.get('FTR'))

        if home_score is None or away_score is None or ftr is None:
            continue

        total_goals = home_score + away_score

        # 用 Bet365 赔率作为代表性终盘赔率快照
        b365h = safe_float(row.get('B365H'))
        b365d = safe_float(row.get('B365D'))
        b365a = safe_float(row.get('B365A'))

        # 计算多家公司平均赔率（更稳定）
        all_h, all_d, all_a = [], [], []
        for prefix in BOOKMAKER_ODDS_COLS:
            h = safe_float(row.get(f'{prefix}H'))
            d = safe_float(row.get(f'{prefix}D'))
            a = safe_float(row.get(f'{prefix}A'))
            if h: all_h.append(h)
            if d: all_d.append(d)
            if a: all_a.append(a)

        avg_h = round(sum(all_h) / len(all_h), 2) if all_h else b365h
        avg_d = round(sum(all_d) / len(all_d), 2) if all_d else b365d
        avg_a = round(sum(all_a) / len(all_a), 2) if all_a else b365a

        # 开盘均值（优先使用市场均值列 AvgH/AvgD/AvgA）
        open_h = safe_float(row.get('AvgH')) or avg_h
        open_d = safe_float(row.get('AvgD')) or avg_d
        open_a = safe_float(row.get('AvgA')) or avg_a

        # 收盘均值（AvgCH/AvgCD/AvgCA）
        close_h = safe_float(row.get('AvgCH'))
        close_d = safe_float(row.get('AvgCD'))
        close_a = safe_float(row.get('AvgCA'))

        # 收盘最大值（MaxCH/MaxCD/MaxCA — 衡量博彩公司分歧）
        max_ch = safe_float(row.get('MaxCH'))
        max_cd = safe_float(row.get('MaxCD'))
        max_ca = safe_float(row.get('MaxCA'))

        # Pinnacle 收盘（最精准博彩公司）
        pin_ch = safe_float(row.get('PSCH'))
        pin_cd = safe_float(row.get('PSCD'))
        pin_ca = safe_float(row.get('PSCA'))

        # 亚盘让球数
        ah_open = safe_float_ah(row.get('AHh'))
        ah_close = safe_float_ah(row.get('AHCh'))

        # ---------- 检查重复 ----------
        existing = db.query(HistoricalResult).filter(
            HistoricalResult.home_team == home_team,
            HistoricalResult.away_team == away_team,
            HistoricalResult.match_date == match_date,
        ).first()
        if existing:
            continue

        # ---------- 写入历史记录（含完整赔率数据） ----------
        hist = HistoricalResult(
            league=league_name,
            season=season_name,
            home_team=home_team,
            away_team=away_team,
            match_date=match_date,
            home_score=home_score,
            away_score=away_score,
            result=ftr,
            total_goals=total_goals,
            home_win_odds=open_h,
            draw_odds=open_d,
            away_win_odds=open_a,
            close_home_odds=close_h,
            close_draw_odds=close_d,
            close_away_odds=close_a,
            max_close_home=max_ch,
            max_close_draw=max_cd,
            max_close_away=max_ca,
            pin_close_home=pin_ch,
            pin_close_draw=pin_cd,
            pin_close_away=pin_ca,
            asian_handicap=ah_open,
            asian_handicap_close=ah_close,
        )
        db.add(hist)
        hist_count += 1

        # 每500条提交一次，避免内存占用过大
        if hist_count % 500 == 0 and hist_count > 0:
            db.commit()
            logger.info(f"  已导入 {hist_count} 场...")

    db.commit()
    logger.info(f"  {league_name} {season_name}: {hist_count} 场比赛")
    return hist_count


def clear_historical_data(db):
    """清空历史数据"""
    hist_deleted = db.query(HistoricalResult).delete()
    db.commit()
    logger.info(f"已清空: {hist_deleted} 条历史记录")


def run_import(leagues=None, seasons=None, clear=False, local_file=None):
    """
    执行数据导入主流程

    参数:
        leagues: 联赛代码列表，如 ['E0', 'SP1']
        seasons: 赛季代码列表，如 ['2425', '2324']
        clear:   是否先清空旧数据
        local_file: 本地CSV文件路径（指定后忽略 leagues/seasons）
    """
    init_db()
    db = SessionLocal()

    total_hist = 0

    try:
        if clear:
            logger.info("正在清空旧的历史数据...")
            clear_historical_data(db)

        if local_file:
            # ---------- 本地文件导入 ----------
            df = load_local_csv(local_file)
            if df is not None:
                # 尝试从 Div 列推断联赛
                league_code = str(df.iloc[0].get('Div', 'UNK')).strip() if 'Div' in df.columns else 'UNK'
                total_hist += import_dataframe(df, league_code, 'unknown', db)
        else:
            # ---------- 在线下载导入 ----------
            if leagues is None:
                leagues = DEFAULT_LEAGUES
            if seasons is None:
                seasons = DEFAULT_SEASONS

            total_tasks = len(leagues) * len(seasons)
            done = 0

            for season in seasons:
                for league in leagues:
                    df = download_csv(league, season)
                    if df is not None:
                        total_hist += import_dataframe(df, league, season, db)
                    done += 1
                    logger.info(f"进度: {done}/{total_tasks}")

        logger.info("=" * 50)
        logger.info("导入完成!")
        logger.info(f"  历史比赛: {total_hist} 场")
        logger.info("=" * 50)

    except Exception as e:
        db.rollback()
        logger.error(f"导入过程出错: {e}")
        raise
    finally:
        db.close()

    return total_hist
