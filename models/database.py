"""
数据库模型定义
包含：赛事、赔率、历史战绩、预测结果
适配 MySQL 8.0，使用 utf8mb4 字符集
"""
from datetime import datetime

from sqlalchemy import create_engine, Column, Integer, String, Float, DateTime, Text, ForeignKey, Index, text
from sqlalchemy.orm import declarative_base, relationship, sessionmaker

from config.settings import SQLALCHEMY_DATABASE_URI, DATABASE

Base = declarative_base()

# MySQL 连接池配置
engine = create_engine(
    SQLALCHEMY_DATABASE_URI,
    echo=False,
    pool_size=10,
    max_overflow=20,
    pool_recycle=3600,
    pool_pre_ping=True,
)
SessionLocal = sessionmaker(bind=engine)


def get_db():
    """获取数据库会话"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def ensure_database():
    """确保 MySQL 中 football 数据库存在，不存在则自动创建"""
    db_name = DATABASE['name']
    server_url = (
        f"mysql+pymysql://{DATABASE['user']}:{DATABASE['password']}"
        f"@{DATABASE['host']}:{DATABASE['port']}"
        f"?charset={DATABASE['charset']}"
    )
    tmp_engine = create_engine(server_url, isolation_level='AUTOCOMMIT')
    with tmp_engine.connect() as conn:
        conn.execute(text(
            f"CREATE DATABASE IF NOT EXISTS `{db_name}` "
            f"CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
        ))
    tmp_engine.dispose()


def init_db():
    """初始化数据库：自动建库 + 建表"""
    ensure_database()
    Base.metadata.create_all(engine)


# ==================== 赛事信息表 ====================
class Match(Base):
    """赛事基本信息"""
    __tablename__ = 'matches'

    id = Column(Integer, primary_key=True, autoincrement=True)
    match_id = Column(String(50), unique=True, nullable=False, comment='比赛唯一标识')
    league = Column(String(100), nullable=False, comment='联赛名称')
    league_id = Column(String(50), comment='联赛ID')
    home_team = Column(String(100), nullable=False, comment='主队')
    away_team = Column(String(100), nullable=False, comment='客队')
    match_time = Column(DateTime, nullable=False, comment='比赛时间')
    jc_number = Column(String(20), comment='竞彩编号')
    status = Column(String(20), default='upcoming', comment='状态: upcoming/live/finished')
    home_score = Column(Integer, comment='主队进球数（赛后填入）')
    away_score = Column(Integer, comment='客队进球数（赛后填入）')
    result = Column(String(10), comment='比赛结果: home_win/draw/away_win')
    game_type = Column(String(20), default='', comment='玩法类型: jczq=竞彩足球, sfc=胜负彩14场')
    issue_number = Column(String(20), comment='足彩期号, 如 26044')
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

    # 关联
    odds = relationship('Odds', back_populates='match', cascade='all, delete-orphan')
    predictions = relationship('Prediction', back_populates='match', cascade='all, delete-orphan')

    __table_args__ = (
        Index('idx_match_time', 'match_time'),
        Index('idx_league', 'league'),
        Index('idx_status', 'status'),
        Index('idx_game_type', 'game_type'),
        Index('idx_issue_number', 'issue_number'),
        {'mysql_engine': 'InnoDB', 'mysql_charset': 'utf8mb4', 'mysql_collate': 'utf8mb4_unicode_ci'},
    )

    def to_dict(self):
        return {
            'match_id': self.match_id,
            'league': self.league,
            'home_team': self.home_team,
            'away_team': self.away_team,
            'match_time': self.match_time.isoformat() if self.match_time else None,
            'jc_number': self.jc_number,
            'status': self.status,
            'home_score': self.home_score,
            'away_score': self.away_score,
            'result': self.result,
            'game_type': self.game_type,
            'issue_number': self.issue_number,
        }


# ==================== 赔率数据表 ====================
class Odds(Base):
    """赔率数据（多家公司、多时间点）"""
    __tablename__ = 'odds'

    id = Column(Integer, primary_key=True, autoincrement=True)
    match_id = Column(String(50), ForeignKey('matches.match_id'), nullable=False)
    bookmaker = Column(String(50), nullable=False, comment='博彩公司: william_hill/bet365/macau等')
    odds_type = Column(String(20), nullable=False, comment='盘口类型: spf/handicap/over_under')

    # 胜平负赔率
    home_win_odds = Column(Float, comment='主胜赔率')
    draw_odds = Column(Float, comment='平局赔率')
    away_win_odds = Column(Float, comment='客胜赔率')

    # 让球盘
    handicap = Column(Float, comment='让球数')
    handicap_home = Column(Float, comment='让球主胜赔率')
    handicap_draw = Column(Float, comment='让球平局赔率')
    handicap_away = Column(Float, comment='让球客胜赔率')

    # 大小球
    total_line = Column(Float, comment='大小球盘口')
    over_odds = Column(Float, comment='大球赔率')
    under_odds = Column(Float, comment='小球赔率')

    is_initial = Column(Integer, default=0, comment='是否为初盘: 0=即时盘, 1=初盘')
    recorded_at = Column(DateTime, default=datetime.now, comment='赔率记录时间')

    match = relationship('Match', back_populates='odds')

    __table_args__ = (
        Index('idx_odds_match', 'match_id'),
        Index('idx_odds_bookmaker', 'bookmaker'),
        Index('idx_odds_time', 'recorded_at'),
        {'mysql_engine': 'InnoDB', 'mysql_charset': 'utf8mb4', 'mysql_collate': 'utf8mb4_unicode_ci'},
    )

    def to_dict(self):
        return {
            'match_id': self.match_id,
            'bookmaker': self.bookmaker,
            'odds_type': self.odds_type,
            'home_win_odds': self.home_win_odds,
            'draw_odds': self.draw_odds,
            'away_win_odds': self.away_win_odds,
            'handicap': self.handicap,
            'handicap_home': self.handicap_home,
            'handicap_draw': self.handicap_draw,
            'handicap_away': self.handicap_away,
            'total_line': self.total_line,
            'over_odds': self.over_odds,
            'under_odds': self.under_odds,
            'is_initial': self.is_initial,
            'recorded_at': self.recorded_at.isoformat() if self.recorded_at else None,
        }


# ==================== 历史战绩表 ====================
class HistoricalResult(Base):
    """球队历史比赛记录"""
    __tablename__ = 'historical_results'

    id = Column(Integer, primary_key=True, autoincrement=True)
    league = Column(String(100), nullable=False)
    season = Column(String(20), nullable=False, comment='赛季: 如 2023-2024')
    home_team = Column(String(100), nullable=False)
    away_team = Column(String(100), nullable=False)
    match_date = Column(DateTime, nullable=False)
    home_score = Column(Integer, nullable=False)
    away_score = Column(Integer, nullable=False)
    result = Column(String(10), nullable=False, comment='home_win/draw/away_win')
    total_goals = Column(Integer, comment='总进球数')

    # 赔率快照（开盘均值，来自 AvgH/AvgD/AvgA）
    home_win_odds = Column(Float, comment='开盘主胜赔率均值')
    draw_odds = Column(Float, comment='开盘平局赔率均值')
    away_win_odds = Column(Float, comment='开盘客胜赔率均值')

    # 收盘赔率（市场均值，来自 AvgCH/AvgCD/AvgCA）
    close_home_odds = Column(Float, comment='收盘主胜赔率均值')
    close_draw_odds = Column(Float, comment='收盘平局赔率均值')
    close_away_odds = Column(Float, comment='收盘客胜赔率均值')

    # 收盘赔率（市场最大值，用于衡量博彩公司分歧）
    max_close_home = Column(Float, comment='收盘主胜最大赔率(MaxCH)')
    max_close_draw = Column(Float, comment='收盘平局最大赔率(MaxCD)')
    max_close_away = Column(Float, comment='收盘客胜最大赔率(MaxCA)')

    # Pinnacle收盘（最精准的博彩公司）
    pin_close_home = Column(Float, comment='Pinnacle收盘主胜(PSCH)')
    pin_close_draw = Column(Float, comment='Pinnacle收盘平局(PSCD)')
    pin_close_away = Column(Float, comment='Pinnacle收盘客胜(PSCA)')

    # 亚盘
    asian_handicap = Column(Float, comment='亚盘开盘让球(AHh)')
    asian_handicap_close = Column(Float, comment='亚盘收盘让球(AHCh)')

    created_at = Column(DateTime, default=datetime.now)

    __table_args__ = (
        Index('idx_hist_teams', 'home_team', 'away_team'),
        Index('idx_hist_league', 'league', 'season'),
        Index('idx_hist_date', 'match_date'),
        {'mysql_engine': 'InnoDB', 'mysql_charset': 'utf8mb4', 'mysql_collate': 'utf8mb4_unicode_ci'},
    )

    def to_dict(self):
        return {
            'league': self.league,
            'season': self.season,
            'home_team': self.home_team,
            'away_team': self.away_team,
            'match_date': self.match_date.isoformat() if self.match_date else None,
            'home_score': self.home_score,
            'away_score': self.away_score,
            'result': self.result,
            'total_goals': self.total_goals,
        }


# ==================== 预测结果表 ====================
class Prediction(Base):
    """模型预测结果"""
    __tablename__ = 'predictions'

    id = Column(Integer, primary_key=True, autoincrement=True)
    match_id = Column(String(50), ForeignKey('matches.match_id'), nullable=False)
    model_name = Column(String(50), nullable=False, comment='模型名称')
    home_win_prob = Column(Float, nullable=False, comment='主胜概率')
    draw_prob = Column(Float, nullable=False, comment='平局概率')
    away_win_prob = Column(Float, nullable=False, comment='客胜概率')
    recommended = Column(String(20), comment='推荐结果')
    confidence = Column(Float, comment='置信度')

    # 扩展预测
    predicted_total_goals = Column(Float, comment='预测总进球数')
    over_prob = Column(Float, comment='大球概率')
    under_prob = Column(Float, comment='小球概率')

    predicted_at = Column(DateTime, default=datetime.now)

    match = relationship('Match', back_populates='predictions')

    __table_args__ = (
        Index('idx_pred_match', 'match_id'),
        Index('idx_pred_model', 'model_name'),
        {'mysql_engine': 'InnoDB', 'mysql_charset': 'utf8mb4', 'mysql_collate': 'utf8mb4_unicode_ci'},
    )

    def to_dict(self):
        return {
            'match_id': self.match_id,
            'model_name': self.model_name,
            'home_win_prob': round(self.home_win_prob, 4),
            'draw_prob': round(self.draw_prob, 4),
            'away_win_prob': round(self.away_win_prob, 4),
            'recommended': self.recommended,
            'confidence': round(self.confidence, 4) if self.confidence else None,
            'predicted_total_goals': self.predicted_total_goals,
            'predicted_at': self.predicted_at.isoformat() if self.predicted_at else None,
        }


# ==================== 赔率走势表 ====================
class OddsTrend(Base):
    """赔率/盘口走势（多时间点，来自500.com等数据源）"""
    __tablename__ = 'odds_trends'

    id = Column(Integer, primary_key=True, autoincrement=True)
    fixture_id = Column(String(50), nullable=False, comment='500.com比赛ID')
    match_id = Column(String(50), comment='关联matches表的match_id')
    bookmaker = Column(String(50), default='avg', comment='博彩公司名称')
    odds_type = Column(String(20), nullable=False, comment='类型: european/asian/over_under')

    home_odds = Column(Float, comment='主胜赔率/上盘水位')
    draw_odds = Column(Float, comment='平局赔率')
    away_odds = Column(Float, comment='客胜赔率/下盘水位')
    handicap_line = Column(Float, comment='亚盘盘口/让球数')
    return_rate = Column(Float, comment='返还率')

    recorded_at = Column(DateTime, comment='赔率记录时间点')
    created_at = Column(DateTime, default=datetime.now)

    __table_args__ = (
        Index('idx_ot_fixture', 'fixture_id'),
        Index('idx_ot_match', 'match_id'),
        Index('idx_ot_type', 'odds_type'),
        Index('idx_ot_time', 'recorded_at'),
        {'mysql_engine': 'InnoDB', 'mysql_charset': 'utf8mb4', 'mysql_collate': 'utf8mb4_unicode_ci'},
    )

    def to_dict(self):
        return {
            'fixture_id': self.fixture_id,
            'match_id': self.match_id,
            'bookmaker': self.bookmaker,
            'odds_type': self.odds_type,
            'home_odds': self.home_odds,
            'draw_odds': self.draw_odds,
            'away_odds': self.away_odds,
            'handicap_line': self.handicap_line,
            'return_rate': self.return_rate,
            'recorded_at': self.recorded_at.isoformat() if self.recorded_at else None,
        }


# ==================== 伤停信息表 ====================
class InjuryInfo(Base):
    """伤停/停赛信息"""
    __tablename__ = 'injury_info'

    id = Column(Integer, primary_key=True, autoincrement=True)
    fixture_id = Column(String(50), nullable=False, comment='500.com比赛ID')
    match_id = Column(String(50), comment='关联matches表的match_id')
    team = Column(String(100), nullable=False, comment='所属球队')
    player_name = Column(String(100), nullable=False, comment='球员姓名')
    injury_type = Column(String(20), comment='类型: injured/suspended/doubtful')
    reason = Column(String(200), comment='伤停原因')
    position = Column(String(20), comment='位置: GK/DF/MF/FW')
    importance = Column(String(10), default='sub', comment='主力/替补: main/sub')

    created_at = Column(DateTime, default=datetime.now)

    __table_args__ = (
        Index('idx_inj_fixture', 'fixture_id'),
        Index('idx_inj_match', 'match_id'),
        Index('idx_inj_team', 'team'),
        {'mysql_engine': 'InnoDB', 'mysql_charset': 'utf8mb4', 'mysql_collate': 'utf8mb4_unicode_ci'},
    )
