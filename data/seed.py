"""
演示数据填充模块
用于开发和测试，生成模拟的历史赛事、赔率数据
"""
import random
import logging
from datetime import datetime, timedelta

from models.database import SessionLocal, Match, Odds, HistoricalResult, init_db

logger = logging.getLogger(__name__)

# 联赛和球队数据
LEAGUES = {
    '英超': [
        '曼城', '阿森纳', '利物浦', '曼联', '切尔西', '热刺',
        '纽卡斯尔', '布莱顿', '阿斯顿维拉', '西汉姆',
    ],
    '西甲': [
        '皇马', '巴萨', '马竞', '塞维利亚', '皇家社会',
        '皇家贝蒂斯', '比利亚雷亚尔', '瓦伦西亚', '毕尔巴鄂', '赫罗纳',
    ],
    '德甲': [
        '拜仁', '多特蒙德', '莱比锡', '勒沃库森', '法兰克福',
        '沃尔夫斯堡', '弗赖堡', '门兴', '柏林联合', '斯图加特',
    ],
    '意甲': [
        '国米', 'AC米兰', '那不勒斯', '尤文', '罗马',
        '拉齐奥', '亚特兰大', '佛罗伦萨', '都灵', '博洛尼亚',
    ],
    '法甲': [
        '巴黎', '马赛', '摩纳哥', '里尔', '尼斯',
        '里昂', '朗斯', '雷恩', '斯特拉斯堡', '蒙彼利埃',
    ],
}

BOOKMAKERS = ['威廉希尔', 'Bet365', '澳门', '立博', '必发']


def _generate_odds(result_bias='home'):
    """
    生成模拟赔率
    result_bias: 影响赔率分布的倾向
    """
    if result_bias == 'home':
        home = round(random.uniform(1.4, 2.5), 2)
        draw = round(random.uniform(3.0, 4.5), 2)
        away = round(random.uniform(2.5, 6.0), 2)
    elif result_bias == 'away':
        home = round(random.uniform(2.5, 6.0), 2)
        draw = round(random.uniform(3.0, 4.5), 2)
        away = round(random.uniform(1.4, 2.5), 2)
    else:
        home = round(random.uniform(2.0, 3.5), 2)
        draw = round(random.uniform(2.8, 3.8), 2)
        away = round(random.uniform(2.0, 3.5), 2)
    return home, draw, away


def _determine_result():
    """随机生成比赛结果（模拟真实分布）"""
    r = random.random()
    if r < 0.45:  # 主胜概率偏高（主场优势）
        return 'home_win'
    elif r < 0.72:
        return 'draw'
    else:
        return 'away_win'


def _generate_score(result):
    """根据结果生成比分"""
    if result == 'home_win':
        home = random.randint(1, 4)
        away = random.randint(0, home - 1)
    elif result == 'away_win':
        away = random.randint(1, 4)
        home = random.randint(0, away - 1)
    else:
        score = random.randint(0, 3)
        home = away = score
    return home, away


def seed_demo_data():
    """填充演示数据"""
    init_db()
    db = SessionLocal()

    try:
        # ========== 1. 生成历史数据（过去3个赛季） ==========
        logger.info("正在生成历史数据...")
        seasons = ['2022-2023', '2023-2024', '2024-2025']
        hist_count = 0

        for season in seasons:
            if season == '2022-2023':
                base_date = datetime(2022, 8, 15)
            elif season == '2023-2024':
                base_date = datetime(2023, 8, 15)
            else:
                base_date = datetime(2024, 8, 15)

            for league, teams in LEAGUES.items():
                # 每个联赛每赛季模拟部分比赛
                for round_num in range(30):
                    random.shuffle(teams)
                    for i in range(0, len(teams) - 1, 2):
                        home_team = teams[i]
                        away_team = teams[i + 1]
                        match_date = base_date + timedelta(days=round_num * 7 + random.randint(0, 2))

                        result = _determine_result()
                        home_score, away_score = _generate_score(result)
                        home_odds, draw_odds, away_odds = _generate_odds(
                            'home' if result == 'home_win' else ('away' if result == 'away_win' else 'draw')
                        )

                        hist = HistoricalResult(
                            league=league,
                            season=season,
                            home_team=home_team,
                            away_team=away_team,
                            match_date=match_date,
                            home_score=home_score,
                            away_score=away_score,
                            result=result,
                            total_goals=home_score + away_score,
                            home_win_odds=home_odds,
                            draw_odds=draw_odds,
                            away_win_odds=away_odds,
                        )
                        db.add(hist)
                        hist_count += 1

        db.commit()
        logger.info(f"已生成 {hist_count} 条历史记录")

        # ========== 2. 生成当日赛事 ==========
        logger.info("正在生成当日赛事...")
        today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        match_count = 0

        for league, teams in LEAGUES.items():
            # 每个联赛当日2-3场比赛
            num_matches = random.randint(2, 3)
            random.shuffle(teams)
            for i in range(num_matches):
                home = teams[i * 2]
                away = teams[i * 2 + 1]
                hour = random.choice([15, 18, 19, 20, 21, 22])
                minute = random.choice([0, 30])

                match_id = f"M{today.strftime('%Y%m%d')}{league[:2]}{match_count:03d}"
                match = Match(
                    match_id=match_id,
                    league=league,
                    home_team=home,
                    away_team=away,
                    match_time=today.replace(hour=hour, minute=minute),
                    jc_number=f"JC{random.randint(1000, 9999)}",
                    status='upcoming',
                )
                db.add(match)
                match_count += 1

                # 为每场比赛生成多家公司赔率
                for bm in BOOKMAKERS:
                    home_odds, draw_odds, away_odds = _generate_odds()

                    # 初盘
                    initial_time = today - timedelta(hours=random.randint(12, 48))
                    odds_initial = Odds(
                        match_id=match_id,
                        bookmaker=bm,
                        odds_type='spf',
                        home_win_odds=home_odds,
                        draw_odds=draw_odds,
                        away_win_odds=away_odds,
                        is_initial=1,
                        recorded_at=initial_time,
                    )
                    db.add(odds_initial)

                    # 模拟赔率变化（2-4次变赔）
                    for j in range(random.randint(2, 4)):
                        change_time = initial_time + timedelta(hours=(j + 1) * 4)
                        h_change = round(random.uniform(-0.15, 0.15), 2)
                        d_change = round(random.uniform(-0.10, 0.10), 2)
                        a_change = round(random.uniform(-0.15, 0.15), 2)

                        odds_live = Odds(
                            match_id=match_id,
                            bookmaker=bm,
                            odds_type='spf',
                            home_win_odds=max(1.05, home_odds + h_change),
                            draw_odds=max(1.05, draw_odds + d_change),
                            away_win_odds=max(1.05, away_odds + a_change),
                            is_initial=0,
                            recorded_at=change_time,
                        )
                        db.add(odds_live)

        db.commit()
        logger.info(f"已生成 {match_count} 场当日赛事（含赔率）")

        logger.info("演示数据填充完成！")
        logger.info(f"  历史记录: {hist_count}")
        logger.info(f"  当日赛事: {match_count}")

    except Exception as e:
        db.rollback()
        logger.error(f"数据填充失败: {e}")
        raise
    finally:
        db.close()


if __name__ == '__main__':
    seed_demo_data()
