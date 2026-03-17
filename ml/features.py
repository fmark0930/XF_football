"""
特征工程模块（赔率驱动）
=========================
核心理念：博彩公司赔率变化蕴含关键信息，赔率调整往往意味着
庄家获取了对比赛结果有影响的新信息。

特征类别（按重要性排列）：
1. 赔率快照：收盘隐含概率（6个）
2. 赔率变化：开→收盘变化百分比、概率偏移（6个）
3. 市场信号：返还率、博彩公司分歧、Pinnacle偏差（4个）
4. 派生特征：热门度、赔率比、亚盘（5个）
5. 球队统计：近期战绩（次要，20个）
6. 比赛上下文：联赛编码（1个）
"""
import math
import logging

import numpy as np
import pandas as pd

from data.processor import DataProcessor
from models.database import SessionLocal, HistoricalResult, OddsTrend, InjuryInfo

logger = logging.getLogger(__name__)

# 主要联赛编码映射
LEAGUE_ENCODING = {
    '英超': 1, 'Premier League': 1,
    '西甲': 2, 'La Liga': 2,
    '德甲': 3, 'Bundesliga': 3,
    '意甲': 4, 'Serie A': 4,
    '法甲': 5, 'Ligue 1': 5,
    '中超': 6, 'Chinese Super League': 6,
    '欧冠': 7, 'Champions League': 7,
    '欧联': 8, 'Europa League': 8,
    '英冠': 9, '西乙': 10, '德乙': 11, '意乙': 12, '法乙': 13,
    '荷甲': 14, '荷乙': 15, '比甲': 16, '葡超': 17, '土超': 18, '希超': 19,
    '日职': 20, '韩K': 21, '澳超': 22, '美职': 23, '巴甲': 24, '阿甲': 25,
    '欧罗巴': 8, '欧联杯': 8, '欧协联': 26,
}

# 统一特征名列表（训练和预测共享）
ODDS_FEATURE_NAMES = [
    # 赔率快照（6）
    'close_home_odds', 'close_draw_odds', 'close_away_odds',
    'close_prob_home', 'close_prob_draw', 'close_prob_away',
    # 赔率变化（6）
    'odds_change_pct_home', 'odds_change_pct_draw', 'odds_change_pct_away',
    'prob_shift_home', 'prob_shift_draw', 'prob_shift_away',
    # 市场信号（4）
    'overround_close', 'overround_change',
    'max_avg_spread', 'pin_market_dev',
    # 派生特征（5）
    'favorite_strength', 'odds_ratio_ha',
    'home_value_shift', 'asian_line', 'asian_line_move',
]

TEAM_FEATURE_NAMES = [
    # 主队近5/10场
    'home_win_rate_5', 'home_draw_rate_5', 'home_lose_rate_5',
    'home_avg_goals_scored_5', 'home_avg_goals_conceded_5',
    'home_win_rate_10', 'home_draw_rate_10', 'home_lose_rate_10',
    'home_avg_goals_scored_10', 'home_avg_goals_conceded_10',
    # 客队近5/10场
    'away_win_rate_5', 'away_draw_rate_5', 'away_lose_rate_5',
    'away_avg_goals_scored_5', 'away_avg_goals_conceded_5',
    'away_win_rate_10', 'away_draw_rate_10', 'away_lose_rate_10',
    'away_avg_goals_scored_10', 'away_avg_goals_conceded_10',
]

CONTEXT_FEATURE_NAMES = [
    'league_code',
]

ALL_FEATURE_NAMES = ODDS_FEATURE_NAMES + TEAM_FEATURE_NAMES + CONTEXT_FEATURE_NAMES


def _safe_div(a, b, default=0.0):
    """安全除法"""
    if b is None or b == 0:
        return default
    return a / b


def _implied_probs(home, draw, away):
    """
    从赔率计算隐含概率（去除庄家利润后归一化）

    返回: (prob_home, prob_draw, prob_away)
    """
    if not home or not draw or not away or home <= 0 or draw <= 0 or away <= 0:
        return 0.0, 0.0, 0.0
    raw_h = 1.0 / home
    raw_d = 1.0 / draw
    raw_a = 1.0 / away
    total = raw_h + raw_d + raw_a
    if total <= 0:
        return 0.0, 0.0, 0.0
    return raw_h / total, raw_d / total, raw_a / total


def _overround(home, draw, away):
    """计算返还率/抽水率: sum(1/odds)，>1 表示庄家有利润"""
    if not home or not draw or not away or home <= 0 or draw <= 0 or away <= 0:
        return 0.0
    return 1.0 / home + 1.0 / draw + 1.0 / away


def compute_odds_features(
    open_home, open_draw, open_away,
    close_home, close_draw, close_away,
    max_close_home=None, max_close_draw=None, max_close_away=None,
    pin_close_home=None, pin_close_draw=None, pin_close_away=None,
    asian_open=None, asian_close=None,
):
    """
    从开盘/收盘赔率计算全部赔率核心特征。

    训练和预测共用此函数，确保特征一致。
    """
    features = {}

    # === 赔率快照 ===
    ch = close_home or open_home or 0.0
    cd = close_draw or open_draw or 0.0
    ca = close_away or open_away or 0.0
    features['close_home_odds'] = ch
    features['close_draw_odds'] = cd
    features['close_away_odds'] = ca

    close_ph, close_pd, close_pa = _implied_probs(ch, cd, ca)
    features['close_prob_home'] = round(close_ph, 6)
    features['close_prob_draw'] = round(close_pd, 6)
    features['close_prob_away'] = round(close_pa, 6)

    # === 赔率变化 ===
    oh = open_home or ch
    od = open_draw or cd
    oa = open_away or ca

    features['odds_change_pct_home'] = round(_safe_div(ch - oh, oh), 6)
    features['odds_change_pct_draw'] = round(_safe_div(cd - od, od), 6)
    features['odds_change_pct_away'] = round(_safe_div(ca - oa, oa), 6)

    open_ph, open_pd, open_pa = _implied_probs(oh, od, oa)
    features['prob_shift_home'] = round(close_ph - open_ph, 6)
    features['prob_shift_draw'] = round(close_pd - open_pd, 6)
    features['prob_shift_away'] = round(close_pa - open_pa, 6)

    # === 市场信号 ===
    overround_c = _overround(ch, cd, ca)
    overround_o = _overround(oh, od, oa)
    features['overround_close'] = round(overround_c, 6)
    features['overround_change'] = round(overround_c - overround_o, 6)

    # 博彩公司分歧: (max - avg) / avg 的最大值
    if max_close_home and max_close_draw and max_close_away and ch > 0 and cd > 0 and ca > 0:
        spread_h = abs(max_close_home - ch) / ch
        spread_d = abs(max_close_draw - cd) / cd
        spread_a = abs(max_close_away - ca) / ca
        features['max_avg_spread'] = round(max(spread_h, spread_d, spread_a), 6)
    else:
        features['max_avg_spread'] = 0.0

    # Pinnacle 偏离市场: Pinnacle 被认为是最精准的博彩公司
    if pin_close_home and ch > 0:
        pin_dev_h = (pin_close_home - ch) / ch
        pin_dev_a = (pin_close_away - ca) / ca if pin_close_away and ca > 0 else 0.0
        features['pin_market_dev'] = round(pin_dev_h - pin_dev_a, 6)
    else:
        features['pin_market_dev'] = 0.0

    # === 派生特征 ===
    probs = [close_ph, close_pd, close_pa]
    sorted_probs = sorted(probs, reverse=True)
    features['favorite_strength'] = round(sorted_probs[0] - sorted_probs[1], 6)

    if ca > 0 and ch > 0:
        features['odds_ratio_ha'] = round(math.log(ch / ca), 6)
    else:
        features['odds_ratio_ha'] = 0.0

    if close_ph > 0 and open_ph > 0:
        features['home_value_shift'] = round(close_ph / open_ph, 6)
    else:
        features['home_value_shift'] = 1.0

    features['asian_line'] = asian_close if asian_close is not None else (asian_open or 0.0)
    if asian_open is not None and asian_close is not None:
        features['asian_line_move'] = round(asian_close - asian_open, 4)
    else:
        features['asian_line_move'] = 0.0

    return features


class FeatureEngineer:
    """特征工程（赔率驱动）"""

    def __init__(self):
        self.processor = DataProcessor()

    def close(self):
        self.processor.close()

    def build_features_for_match(self, match_id, home_team, away_team, league):
        """
        为单场比赛构建完整特征向量（预测时调用）

        从 odds_trends 表读取赔率走势，计算赔率核心特征；
        球队统计作为次要特征补充。
        """
        features = {}

        # 1. 赔率核心特征（从 odds_trends 表）
        odds_features = self._build_live_odds_features(match_id)
        features.update(odds_features)

        # 2. 球队统计（次要）
        home_features = self._build_team_features(home_team, prefix='home')
        away_features = self._build_team_features(away_team, prefix='away')
        features.update(home_features)
        features.update(away_features)

        # 3. 比赛上下文
        features['league_code'] = LEAGUE_ENCODING.get(league, 0)

        return features

    def build_training_dataset(self):
        """
        从历史数据构建训练数据集。

        核心改进：从 HistoricalResult 的开盘/收盘赔率计算真实赔率特征，
        不再硬编码为 0.0。
        """
        db = SessionLocal()
        try:
            records = db.query(HistoricalResult).filter(
                HistoricalResult.home_win_odds.isnot(None),
            ).order_by(HistoricalResult.match_date).all()

            if not records:
                logger.warning("无历史数据，无法构建训练集")
                return np.array([]), np.array([]), []

            logger.info(f"读取到 {len(records)} 条有赔率的历史记录")

            # 先转为 DataFrame 用于球队统计计算
            hist_data = []
            for r in records:
                hist_data.append({
                    'home_team': r.home_team,
                    'away_team': r.away_team,
                    'match_date': r.match_date,
                    'home_score': r.home_score,
                    'away_score': r.away_score,
                    'result': r.result,
                })
            hist_df = pd.DataFrame(hist_data)

            features_list = []
            labels = []
            label_map = {'home_win': 0, 'draw': 1, 'away_win': 2}

            for idx, r in enumerate(records):
                # --- 赔率核心特征 ---
                odds_feats = compute_odds_features(
                    open_home=r.home_win_odds,
                    open_draw=r.draw_odds,
                    open_away=r.away_win_odds,
                    close_home=r.close_home_odds,
                    close_draw=r.close_draw_odds,
                    close_away=r.close_away_odds,
                    max_close_home=r.max_close_home,
                    max_close_draw=r.max_close_draw,
                    max_close_away=r.max_close_away,
                    pin_close_home=r.pin_close_home,
                    pin_close_draw=r.pin_close_draw,
                    pin_close_away=r.pin_close_away,
                    asian_open=r.asian_handicap,
                    asian_close=r.asian_handicap_close,
                )

                # 跳过没有有效赔率快照的记录
                if odds_feats['close_prob_home'] == 0:
                    continue

                features = dict(odds_feats)

                # --- 球队统计（次要特征） ---
                prior_df = hist_df.iloc[:idx]  # 该比赛之前的所有记录
                home_stats = self.processor.calculate_team_recent_stats(
                    prior_df, r.home_team, n_recent=5
                )
                away_stats = self.processor.calculate_team_recent_stats(
                    prior_df, r.away_team, n_recent=5
                )
                for k, v in home_stats.items():
                    features[f'home_{k}_5'] = v
                for k, v in away_stats.items():
                    features[f'away_{k}_5'] = v

                home_stats_10 = self.processor.calculate_team_recent_stats(
                    prior_df, r.home_team, n_recent=10
                )
                away_stats_10 = self.processor.calculate_team_recent_stats(
                    prior_df, r.away_team, n_recent=10
                )
                for k, v in home_stats_10.items():
                    features[f'home_{k}_10'] = v
                for k, v in away_stats_10.items():
                    features[f'away_{k}_10'] = v

                # --- 联赛编码 ---
                features['league_code'] = LEAGUE_ENCODING.get(r.league, 0)

                features_list.append(features)
                labels.append(label_map.get(r.result, 0))

            if not features_list:
                return np.array([]), np.array([]), []

            # 确保所有特征字典有相同的键
            all_keys = ALL_FEATURE_NAMES
            for feat_dict in features_list:
                for key in all_keys:
                    feat_dict.setdefault(key, 0.0)

            df = pd.DataFrame(features_list)
            # 按统一顺序排列特征
            df = df.reindex(columns=all_keys, fill_value=0.0)
            feature_names = list(df.columns)
            X = df.values.astype(np.float64)
            y = np.array(labels)

            X = np.nan_to_num(X, nan=0.0)

            logger.info(f"构建训练集完成: {X.shape[0]} 样本, {X.shape[1]} 特征")
            logger.info(f"  赔率核心特征: {len(ODDS_FEATURE_NAMES)} 个")
            logger.info(f"  球队统计特征: {len(TEAM_FEATURE_NAMES)} 个")
            return X, y, feature_names

        finally:
            db.close()

    def _build_live_odds_features(self, match_id):
        """
        从 odds_trends 表构建赔率核心特征（预测时用）

        将走势数据的第一条作为"开盘"，最后一条作为"收盘"，
        以此计算与训练数据一致的特征。
        """
        db = SessionLocal()
        try:
            # 欧赔走势
            trends = db.query(OddsTrend).filter(
                OddsTrend.match_id == match_id,
                OddsTrend.odds_type == 'european',
            ).order_by(OddsTrend.recorded_at).all()

            if not trends:
                # 尝试从 Odds 表获取基础赔率
                from models.database import Odds
                odds_records = db.query(Odds).filter(
                    Odds.match_id == match_id,
                ).order_by(Odds.recorded_at).all()
                if odds_records:
                    first = odds_records[0]
                    last = odds_records[-1]
                    return compute_odds_features(
                        open_home=first.home_win_odds,
                        open_draw=first.draw_odds,
                        open_away=first.away_win_odds,
                        close_home=last.home_win_odds,
                        close_draw=last.draw_odds,
                        close_away=last.away_win_odds,
                    )
                return {name: 0.0 for name in ODDS_FEATURE_NAMES}

            first = trends[0]
            last = trends[-1]

            # 用走势数据的标准差作为"博彩公司分歧"的近似
            home_odds_list = [t.home_odds for t in trends if t.home_odds]
            draw_odds_list = [t.draw_odds for t in trends if t.draw_odds]
            away_odds_list = [t.away_odds for t in trends if t.away_odds]

            max_close_h = max(home_odds_list) if home_odds_list else None
            max_close_d = max(draw_odds_list) if draw_odds_list else None
            max_close_a = max(away_odds_list) if away_odds_list else None

            # 亚盘
            asian_current = db.query(OddsTrend).filter(
                OddsTrend.match_id == match_id,
                OddsTrend.odds_type == 'asian',
            ).order_by(OddsTrend.recorded_at.desc()).first()

            asian_initial = db.query(OddsTrend).filter(
                OddsTrend.match_id == match_id,
                OddsTrend.odds_type == 'asian_initial',
            ).first()

            asian_open = asian_initial.handicap_line if asian_initial else None
            asian_close = asian_current.handicap_line if asian_current else None

            return compute_odds_features(
                open_home=first.home_odds,
                open_draw=first.draw_odds,
                open_away=first.away_odds,
                close_home=last.home_odds,
                close_draw=last.draw_odds,
                close_away=last.away_odds,
                max_close_home=max_close_h,
                max_close_draw=max_close_d,
                max_close_away=max_close_a,
                pin_close_home=None,
                pin_close_draw=None,
                pin_close_away=None,
                asian_open=asian_open,
                asian_close=asian_close,
            )

        except Exception as e:
            logger.warning(f"构建赔率走势特征失败: {e}")
            return {name: 0.0 for name in ODDS_FEATURE_NAMES}
        finally:
            db.close()

    def _build_team_features(self, team, prefix='home'):
        """构建球队统计特征（次要）"""
        hist_df = self.processor.get_historical_df(team=team, limit=50)

        stats_5 = self.processor.calculate_team_recent_stats(hist_df, team, n_recent=5)
        stats_10 = self.processor.calculate_team_recent_stats(hist_df, team, n_recent=10)

        features = {}
        for k, v in stats_5.items():
            features[f'{prefix}_{k}_5'] = v
        for k, v in stats_10.items():
            features[f'{prefix}_{k}_10'] = v

        return features

    def get_feature_names(self):
        """获取所有特征名称（与训练时一致）"""
        return list(ALL_FEATURE_NAMES)
