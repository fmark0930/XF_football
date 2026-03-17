"""
小封足球预测系统 - 主入口
===============================
功能：
  python main.py runserver          启动Flask API服务
  python main.py initdb             初始化数据库
  python main.py seed               填充演示数据
  python main.py import_csv         下载并导入真实历史数据（football-data.co.uk）
  python main.py import_csv --clear 清空旧数据后重新导入
  python main.py train              训练预测模型
  python main.py predict <id>       预测指定比赛
  python main.py collect            执行数据采集
  python main.py jingcai            采集今日竞彩赛事 + 赔率走势 + 伤停
  python main.py jingcai predict    采集后立即预测竞彩比赛
  python main.py sfc                采集当前期胜负彩(选14场) + 赔率走势
  python main.py sfc predict        采集后立即预测胜负彩全部14场
  python main.py info               查看系统状态

免责声明：仅供娱乐参考，理性购彩，禁止未成年人参与。
"""
import sys
import logging

from loguru import logger

# 配置日志
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(name)s: %(message)s',
)


def cmd_initdb():
    """初始化数据库"""
    from models.database import init_db
    init_db()
    logger.info("数据库初始化完成")


def cmd_seed():
    """填充演示数据（用于开发测试）"""
    from models.database import init_db
    init_db()

    from data.seed import seed_demo_data
    seed_demo_data()
    logger.info("演示数据填充完成")


def cmd_import_csv(args):
    """下载并导入 football-data.co.uk 真实历史数据"""
    from data.import_csv import run_import, DEFAULT_LEAGUES, DEFAULT_SEASONS, LEAGUE_MAP, SEASON_MAP

    # 解析参数
    clear = '--clear' in args
    local_file = None
    leagues = None
    seasons = None

    i = 0
    while i < len(args):
        if args[i] == '--file' and i + 1 < len(args):
            local_file = args[i + 1]
            i += 2
        elif args[i] == '--leagues' and i + 1 < len(args):
            leagues = args[i + 1].split(',')
            i += 2
        elif args[i] == '--seasons' and i + 1 < len(args):
            seasons = args[i + 1].split(',')
            i += 2
        else:
            i += 1

    if not local_file:
        use_leagues = leagues or DEFAULT_LEAGUES
        use_seasons = seasons or DEFAULT_SEASONS
        logger.info("即将导入以下数据:")
        logger.info(f"  联赛: {', '.join(LEAGUE_MAP.get(l, l) for l in use_leagues)}")
        logger.info(f"  赛季: {', '.join(SEASON_MAP.get(s, s) for s in use_seasons)}")
        logger.info(f"  清空旧数据: {'是' if clear else '否'}")

    run_import(leagues=leagues, seasons=seasons, clear=clear, local_file=local_file)


def cmd_train():
    """训练预测模型"""
    from ml.trainer import ModelTrainer
    trainer = ModelTrainer()
    results = trainer.train()
    if results:
        trainer.save_models()
        logger.info("模型训练并保存完成")
        for name, score in results.items():
            logger.info(f"  {name}: {score:.4f}")
    else:
        logger.warning("训练失败，请确保数据库中有足够的历史数据")


def cmd_predict(match_id):
    """预测指定比赛"""
    from models.database import SessionLocal, Match
    from ml.predictor import Predictor

    db = SessionLocal()
    match = db.query(Match).filter_by(match_id=match_id).first()
    db.close()

    if not match:
        logger.error(f"比赛 {match_id} 不存在")
        return

    predictor = Predictor()
    result = predictor.predict(
        match.match_id, match.home_team, match.away_team, match.league
    )

    logger.info(f"比赛: {match.home_team} vs {match.away_team}")
    logger.info(f"联赛: {match.league}")
    logger.info(f"预测模型: {result['model_name']}")
    logger.info(f"主胜概率: {result['home_win_prob']:.2%}")
    logger.info(f"平局概率: {result['draw_prob']:.2%}")
    logger.info(f"客胜概率: {result['away_win_prob']:.2%}")
    logger.info(f"推荐结果: {result.get('recommended_cn', result['recommended'])}")
    logger.info(f"置信度:   {result['confidence']:.2%}")


def cmd_collect():
    """执行数据采集"""
    from data.collector import DataCollector
    collector = DataCollector()
    count = collector.collect_today_matches()
    logger.info(f"采集完成，新增 {count} 场赛事")


def cmd_jingcai(args):
    """采集竞彩足球赛事数据（赛事+赔率走势+亚盘+伤停）"""
    from data.jingcai import run_jingcai, run_jingcai_predict

    # 解析参数
    date = None
    do_predict = False

    i = 0
    while i < len(args):
        if args[i] == '--date' and i + 1 < len(args):
            date = args[i + 1]
            i += 2
        elif args[i] == 'predict':
            do_predict = True
            i += 1
        else:
            i += 1

    if do_predict:
        run_jingcai_predict(date)
    else:
        run_jingcai(date)


def cmd_sfc(args):
    """采集胜负彩(选14场)赛事数据 + 赔率走势"""
    from data.jingcai import run_sfc, run_sfc_predict

    # 解析参数
    expect = None
    do_predict = False

    i = 0
    while i < len(args):
        if args[i] == '--expect' and i + 1 < len(args):
            expect = args[i + 1]
            i += 2
        elif args[i] == 'predict':
            do_predict = True
            i += 1
        else:
            i += 1

    if do_predict:
        run_sfc_predict(expect)
    else:
        run_sfc(expect)


def cmd_runserver():
    """启动Flask API服务"""
    from api.app import create_app
    from config.settings import FLASK_HOST, FLASK_PORT, FLASK_DEBUG

    application = create_app()
    logger.info(f"启动API服务: http://{FLASK_HOST}:{FLASK_PORT}")
    logger.info("接口列表:")
    logger.info("  GET /api/matches/today          - 当日赛事列表")
    logger.info("  GET /api/matches/<id>/prediction - 比赛预测")
    logger.info("  GET /api/matches/<id>/odds       - 赔率走势")
    logger.info("  GET /api/model/info              - 模型信息")
    logger.info("  GET /api/history/accuracy         - 历史准确率")
    logger.info("  GET /api/sfc/current              - 当前期胜负彩+预测")
    logger.info("  GET /api/sfc/<issue>/predict      - 指定期胜负彩预测")
    application.run(host=FLASK_HOST, port=FLASK_PORT, debug=FLASK_DEBUG)


def cmd_info():
    """查看系统状态"""
    from models.database import SessionLocal, Match, Odds, HistoricalResult, Prediction, OddsTrend, InjuryInfo

    db = SessionLocal()
    try:
        match_count = db.query(Match).count()
        jc_count = db.query(Match).filter(Match.match_id.like('jc_%')).count()
        sfc_count = db.query(Match).filter(Match.game_type == 'sfc').count()
        sfc_latest = db.query(Match.issue_number).filter(
            Match.game_type == 'sfc', Match.issue_number.isnot(None)
        ).order_by(Match.issue_number.desc()).first()
        odds_count = db.query(Odds).count()
        hist_count = db.query(HistoricalResult).count()
        pred_count = db.query(Prediction).count()
        trend_count = db.query(OddsTrend).count()
        injury_count = db.query(InjuryInfo).count()

        logger.info("=" * 50)
        logger.info("小封足球预测系统 - 状态信息")
        logger.info("=" * 50)
        logger.info(f"赛事记录数:     {match_count} (竞彩: {jc_count}, 胜负彩: {sfc_count})")
        if sfc_latest and sfc_latest[0]:
            logger.info(f"胜负彩最新期号: 第{sfc_latest[0]}期")
        logger.info(f"赔率记录数:     {odds_count}")
        logger.info(f"赔率走势记录数: {trend_count}")
        logger.info(f"伤停信息记录数: {injury_count}")
        logger.info(f"历史战绩记录数: {hist_count}")
        logger.info(f"预测记录数:     {pred_count}")

        from ml.predictor import Predictor
        predictor = Predictor()
        model_info = predictor.get_model_info()
        logger.info(f"模型状态:       {'就绪' if model_info['is_ready'] else '未就绪'}")
        logger.info(f"已加载模型:     {', '.join(model_info['loaded_models']) or '无'}")
        if model_info.get('last_trained'):
            logger.info(f"上次训练时间:   {model_info['last_trained']}")
        logger.info("=" * 50)
    finally:
        db.close()


def print_usage():
    """打印使用说明"""
    print(__doc__)
    print("用法: python main.py <command>")
    print()
    print("可用命令:")
    print("  runserver          启动Flask API服务")
    print("  initdb             初始化数据库")
    print("  seed               填充演示数据")
    print("  import_csv         下载并导入真实历史数据")
    print("    --clear            清空旧数据后导入")
    print("    --leagues E0,SP1   指定联赛 (E0英超/SP1西甲/D1德甲/I1意甲/F1法甲)")
    print("    --seasons 2425     指定赛季")
    print("    --file data.csv    从本地CSV导入")
    print("  train              训练预测模型")
    print("  predict <id>       预测指定比赛")
    print("  collect            执行数据采集")
    print("  jingcai            采集今日竞彩赛事+赔率走势+亚盘+伤停")
    print("    --date 2026-03-15  指定日期")
    print("    predict            采集后立即预测所有竞彩比赛")
    print("  sfc                采集当前期胜负彩(选14场)赛事+赔率走势")
    print("    --expect 26044     指定期号")
    print("    predict            采集后预测全部14场")
    print("  info               查看系统状态")


if __name__ == '__main__':
    if len(sys.argv) < 2:
        print_usage()
        sys.exit(0)

    command = sys.argv[1].lower()

    if command == 'runserver':
        cmd_runserver()
    elif command == 'initdb':
        cmd_initdb()
    elif command == 'seed':
        cmd_seed()
    elif command == 'import_csv':
        cmd_import_csv(sys.argv[2:])
    elif command == 'train':
        cmd_train()
    elif command == 'predict':
        if len(sys.argv) < 3:
            print("用法: python main.py predict <match_id>")
            sys.exit(1)
        cmd_predict(sys.argv[2])
    elif command == 'collect':
        cmd_collect()
    elif command == 'jingcai':
        cmd_jingcai(sys.argv[2:])
    elif command == 'sfc':
        cmd_sfc(sys.argv[2:])
    elif command == 'info':
        cmd_info()
    else:
        print(f"未知命令: {command}")
        print_usage()
        sys.exit(1)
