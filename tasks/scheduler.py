"""
Celery 定时任务模块
任务调度：
- 每日 00:30  拉取当天赛事列表
- 每日 01:00  拉取初盘赔率
- 每小时      更新即时赔率，重新计算预测
- 赛后次日    拉取实际结果，存入历史库
"""
import logging
from datetime import datetime

from celery import Celery
from celery.schedules import crontab

from config.settings import CELERY_BROKER_URL, CELERY_RESULT_BACKEND, CELERY_TIMEZONE

logger = logging.getLogger(__name__)

# ==================== Celery 应用初始化 ====================
celery_app = Celery(
    'football_tasks',
    broker=CELERY_BROKER_URL,
    backend=CELERY_RESULT_BACKEND,
)

celery_app.conf.update(
    timezone=CELERY_TIMEZONE,
    enable_utc=False,
    task_serializer='json',
    accept_content=['json'],
    result_serializer='json',
    task_track_started=True,
    worker_max_tasks_per_child=100,
)

# ==================== 定时任务调度 ====================
celery_app.conf.beat_schedule = {
    # 每日 00:30 拉取当天赛事列表
    'fetch-daily-matches': {
        'task': 'tasks.scheduler.fetch_today_matches',
        'schedule': crontab(hour=0, minute=30),
        'args': (),
    },
    # 每日 01:00 拉取初盘赔率
    'fetch-initial-odds': {
        'task': 'tasks.scheduler.fetch_initial_odds',
        'schedule': crontab(hour=1, minute=0),
        'args': (),
    },
    # 每小时更新即时赔率
    'update-live-odds': {
        'task': 'tasks.scheduler.update_live_odds',
        'schedule': crontab(minute=0),  # 每小时整点
        'args': (),
    },
    # 每日 08:00 更新昨日比赛结果
    'fetch-match-results': {
        'task': 'tasks.scheduler.fetch_match_results',
        'schedule': crontab(hour=8, minute=0),
        'args': (),
    },
    # 每月1日 02:00 重新训练模型
    'retrain-model': {
        'task': 'tasks.scheduler.retrain_model',
        'schedule': crontab(hour=2, minute=0, day_of_month=1),
        'args': (),
    },
}


# ==================== 任务定义 ====================

@celery_app.task(name='tasks.scheduler.fetch_today_matches')
def fetch_today_matches():
    """拉取当日赛事列表"""
    logger.info(f"[定时任务] 开始拉取当日赛事 - {datetime.now()}")
    try:
        from data.collector import DataCollector
        collector = DataCollector()
        count = collector.collect_today_matches()
        logger.info(f"[定时任务] 拉取完成，新增 {count} 场赛事")
        return {'status': 'success', 'new_matches': count}
    except Exception as e:
        logger.error(f"[定时任务] 拉取赛事失败: {e}")
        return {'status': 'error', 'message': str(e)}


@celery_app.task(name='tasks.scheduler.fetch_initial_odds')
def fetch_initial_odds():
    """拉取初盘赔率"""
    logger.info(f"[定时任务] 开始拉取初盘赔率 - {datetime.now()}")
    try:
        from data.collector import DataCollector
        from models.database import SessionLocal, Match

        collector = DataCollector()
        db = SessionLocal()

        today_matches = db.query(Match).filter(
            Match.status == 'upcoming'
        ).all()

        total = 0
        for match in today_matches:
            count = collector.collect_odds(match.match_id)
            total += count

        db.close()
        logger.info(f"[定时任务] 初盘赔率拉取完成，共 {total} 条")
        return {'status': 'success', 'odds_count': total}
    except Exception as e:
        logger.error(f"[定时任务] 拉取赔率失败: {e}")
        return {'status': 'error', 'message': str(e)}


@celery_app.task(name='tasks.scheduler.update_live_odds')
def update_live_odds():
    """更新即时赔率并重新计算预测"""
    logger.info(f"[定时任务] 开始更新即时赔率 - {datetime.now()}")
    try:
        from data.collector import DataCollector
        from models.database import SessionLocal, Match, Prediction
        from ml.predictor import Predictor

        collector = DataCollector()
        db = SessionLocal()

        upcoming = db.query(Match).filter(
            Match.status == 'upcoming'
        ).all()

        odds_count = 0
        for match in upcoming:
            count = collector.collect_odds(match.match_id)
            odds_count += count

        # 赔率更新后重新计算预测
        predictor = Predictor()
        if predictor.is_ready:
            for match in upcoming:
                pred = predictor.predict(
                    match.match_id, match.home_team, match.away_team, match.league
                )
                # 保存预测到数据库
                prediction = Prediction(
                    match_id=match.match_id,
                    model_name=pred['model_name'],
                    home_win_prob=pred['home_win_prob'],
                    draw_prob=pred['draw_prob'],
                    away_win_prob=pred['away_win_prob'],
                    recommended=pred['recommended'],
                    confidence=pred['confidence'],
                )
                db.add(prediction)

            db.commit()

        db.close()
        logger.info(f"[定时任务] 即时赔率更新完成，{odds_count} 条赔率")
        return {'status': 'success', 'odds_count': odds_count}
    except Exception as e:
        logger.error(f"[定时任务] 更新赔率失败: {e}")
        return {'status': 'error', 'message': str(e)}


@celery_app.task(name='tasks.scheduler.fetch_match_results')
def fetch_match_results():
    """赛后拉取实际比赛结果"""
    logger.info(f"[定时任务] 开始拉取比赛结果 - {datetime.now()}")
    try:
        from data.collector import DataCollector
        collector = DataCollector()
        collector.collect_match_results()
        logger.info("[定时任务] 比赛结果更新完成")
        return {'status': 'success'}
    except Exception as e:
        logger.error(f"[定时任务] 拉取结果失败: {e}")
        return {'status': 'error', 'message': str(e)}


@celery_app.task(name='tasks.scheduler.retrain_model')
def retrain_model():
    """定期重新训练模型"""
    logger.info(f"[定时任务] 开始重新训练模型 - {datetime.now()}")
    try:
        from ml.trainer import ModelTrainer
        trainer = ModelTrainer()
        results = trainer.train()
        if results:
            trainer.save_models()
            logger.info(f"[定时任务] 模型重训练完成: {results}")
            return {'status': 'success', 'results': {k: float(v) for k, v in results.items()}}
        else:
            logger.warning("[定时任务] 模型训练失败，数据不足")
            return {'status': 'warning', 'message': '训练数据不足'}
    except Exception as e:
        logger.error(f"[定时任务] 模型训练失败: {e}")
        return {'status': 'error', 'message': str(e)}
