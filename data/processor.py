"""
数据处理模块
负责数据清洗、转换和预处理
"""
import logging
from datetime import datetime, timedelta

import pandas as pd
import numpy as np

from models.database import SessionLocal, Match, Odds, HistoricalResult

logger = logging.getLogger(__name__)


class DataProcessor:
    """数据处理器"""

    def __init__(self):
        self.db = SessionLocal()

    def close(self):
        self.db.close()

    def get_today_matches_df(self):
        """获取当日赛事DataFrame"""
        today_start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        today_end = today_start + timedelta(days=1)

        matches = self.db.query(Match).filter(
            Match.match_time >= today_start,
            Match.match_time < today_end
        ).all()

        if not matches:
            return pd.DataFrame()

        data = [m.to_dict() for m in matches]
        return pd.DataFrame(data)

    def get_match_odds_df(self, match_id):
        """获取指定比赛的赔率变化DataFrame"""
        odds = self.db.query(Odds).filter(
            Odds.match_id == match_id
        ).order_by(Odds.recorded_at).all()

        if not odds:
            return pd.DataFrame()

        data = [o.to_dict() for o in odds]
        return pd.DataFrame(data)

    def get_historical_df(self, team=None, league=None, limit=100):
        """获取历史数据DataFrame"""
        query = self.db.query(HistoricalResult)

        if team:
            query = query.filter(
                (HistoricalResult.home_team == team) |
                (HistoricalResult.away_team == team)
            )
        if league:
            query = query.filter(HistoricalResult.league == league)

        results = query.order_by(HistoricalResult.match_date.desc()).limit(limit).all()

        if not results:
            return pd.DataFrame()

        data = [r.to_dict() for r in results]
        return pd.DataFrame(data)

    def get_head_to_head(self, team_a, team_b, limit=20):
        """获取两队历史交锋记录"""
        results = self.db.query(HistoricalResult).filter(
            ((HistoricalResult.home_team == team_a) & (HistoricalResult.away_team == team_b)) |
            ((HistoricalResult.home_team == team_b) & (HistoricalResult.away_team == team_a))
        ).order_by(HistoricalResult.match_date.desc()).limit(limit).all()

        if not results:
            return pd.DataFrame()

        data = [r.to_dict() for r in results]
        return pd.DataFrame(data)

    @staticmethod
    def clean_odds_data(df):
        """清洗赔率数据"""
        if df.empty:
            return df

        # 去除异常值（赔率应在合理范围内）
        odds_cols = ['home_win_odds', 'draw_odds', 'away_win_odds']
        for col in odds_cols:
            if col in df.columns:
                df[col] = pd.to_numeric(df[col], errors='coerce')
                df = df[(df[col] > 1.0) & (df[col] < 50.0)]

        # 去重
        df = df.drop_duplicates(subset=['match_id', 'bookmaker', 'recorded_at'])

        return df

    @staticmethod
    def calculate_team_recent_stats(df, team, n_recent=5):
        """
        计算球队近期战绩统计

        参数:
            df: 历史数据 DataFrame
            team: 球队名称
            n_recent: 近几场

        返回:
            dict: 包含胜率、平率、负率、场均进球、场均失球
        """
        if df.empty:
            return {
                'win_rate': 0.0, 'draw_rate': 0.0, 'lose_rate': 0.0,
                'avg_goals_scored': 0.0, 'avg_goals_conceded': 0.0,
            }

        # 筛选该球队参与的比赛
        team_matches = df[
            (df['home_team'] == team) | (df['away_team'] == team)
        ].head(n_recent)

        if team_matches.empty:
            return {
                'win_rate': 0.0, 'draw_rate': 0.0, 'lose_rate': 0.0,
                'avg_goals_scored': 0.0, 'avg_goals_conceded': 0.0,
            }

        total = len(team_matches)
        wins = 0
        draws = 0
        goals_scored = 0
        goals_conceded = 0

        for _, row in team_matches.iterrows():
            is_home = row['home_team'] == team
            if is_home:
                gs = row['home_score']
                gc = row['away_score']
            else:
                gs = row['away_score']
                gc = row['home_score']

            goals_scored += gs
            goals_conceded += gc

            if gs > gc:
                wins += 1
            elif gs == gc:
                draws += 1

        return {
            'win_rate': round(wins / total, 4),
            'draw_rate': round(draws / total, 4),
            'lose_rate': round((total - wins - draws) / total, 4),
            'avg_goals_scored': round(goals_scored / total, 2),
            'avg_goals_conceded': round(goals_conceded / total, 2),
        }

    @staticmethod
    def calculate_odds_features(odds_df):
        """
        从赔率数据计算特征

        返回:
            dict: 赔率特征
        """
        if odds_df.empty:
            return {
                'avg_home_odds': 0.0, 'avg_draw_odds': 0.0, 'avg_away_odds': 0.0,
                'odds_home_change': 0.0, 'odds_draw_change': 0.0, 'odds_away_change': 0.0,
            }

        # 多家公司平均赔率
        latest = odds_df.sort_values('recorded_at').groupby('bookmaker').last()
        avg_home = latest['home_win_odds'].mean() if 'home_win_odds' in latest.columns else 0.0
        avg_draw = latest['draw_odds'].mean() if 'draw_odds' in latest.columns else 0.0
        avg_away = latest['away_win_odds'].mean() if 'away_win_odds' in latest.columns else 0.0

        # 赔率变化量（最新 - 初盘）
        initial = odds_df[odds_df['is_initial'] == 1]
        current = odds_df.sort_values('recorded_at').groupby('bookmaker').last()

        home_change = 0.0
        draw_change = 0.0
        away_change = 0.0

        if not initial.empty and not current.empty:
            init_avg_home = initial['home_win_odds'].mean()
            init_avg_draw = initial['draw_odds'].mean()
            init_avg_away = initial['away_win_odds'].mean()
            home_change = avg_home - init_avg_home
            draw_change = avg_draw - init_avg_draw
            away_change = avg_away - init_avg_away

        return {
            'avg_home_odds': round(avg_home, 4),
            'avg_draw_odds': round(avg_draw, 4),
            'avg_away_odds': round(avg_away, 4),
            'odds_home_change': round(home_change, 4),
            'odds_draw_change': round(draw_change, 4),
            'odds_away_change': round(away_change, 4),
        }
