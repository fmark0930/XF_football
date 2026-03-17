"""
Flask REST API
提供以下接口：
- GET /api/matches/today     获取当日赛事列表
- GET /api/matches/<id>/prediction  获取比赛预测
- GET /api/matches/<id>/odds  获取赔率历史变化
- GET /api/model/info        获取模型信息
- GET /api/jingcai/today     今日竞彩赛事+预测
- GET /api/jingcai/<id>/detail  竞彩比赛详情(赔率走势+伤停+预测)
"""
import logging
from datetime import datetime, timedelta

from flask import Flask, jsonify, request
from flask_cors import CORS

from config.settings import SECRET_KEY, FLASK_DEBUG
from models.database import SessionLocal, Match, Odds, Prediction, OddsTrend, InjuryInfo, init_db
from ml.predictor import Predictor
from data.processor import DataProcessor

logger = logging.getLogger(__name__)

app = Flask(__name__)
app.config['SECRET_KEY'] = SECRET_KEY
CORS(app)

# 全局预测器（延迟初始化）
_predictor = None


def get_predictor():
    global _predictor
    if _predictor is None:
        _predictor = Predictor()
    return _predictor


# ==================== 免责声明 ====================
DISCLAIMER = "仅供娱乐参考，理性购彩，禁止未成年人参与。预测结果不构成任何投注建议。"


# ==================== 接口定义 ====================

@app.route('/api/matches/today', methods=['GET'])
def get_today_matches():
    """获取当日赛事列表"""
    db = SessionLocal()
    try:
        today_start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        today_end = today_start + timedelta(days=1)

        matches = db.query(Match).filter(
            Match.match_time >= today_start,
            Match.match_time < today_end
        ).order_by(Match.match_time).all()

        result = []
        predictor = get_predictor()

        for m in matches:
            match_data = m.to_dict()

            # 附加简要预测信息
            if predictor.is_ready:
                pred = predictor.predict(
                    m.match_id, m.home_team, m.away_team, m.league
                )
                match_data['prediction_summary'] = {
                    'home_win_prob': pred['home_win_prob'],
                    'draw_prob': pred['draw_prob'],
                    'away_win_prob': pred['away_win_prob'],
                    'recommended': pred['recommended_cn'],
                }

            result.append(match_data)

        return jsonify({
            'code': 200,
            'data': result,
            'total': len(result),
            'disclaimer': DISCLAIMER,
        })
    except Exception as e:
        logger.error(f"获取赛事列表失败: {e}")
        return jsonify({'code': 500, 'message': '服务器内部错误'}), 500
    finally:
        db.close()


@app.route('/api/matches/<match_id>/prediction', methods=['GET'])
def get_match_prediction(match_id):
    """获取指定比赛的预测结果"""
    model_name = request.args.get('model', None)

    db = SessionLocal()
    try:
        match = db.query(Match).filter_by(match_id=match_id).first()
        if not match:
            return jsonify({'code': 404, 'message': '比赛不存在'}), 404

        predictor = get_predictor()
        prediction = predictor.predict(
            match_id=match.match_id,
            home_team=match.home_team,
            away_team=match.away_team,
            league=match.league,
            model_name=model_name,
        )

        # 历史交锋数据
        processor = DataProcessor()
        try:
            h2h_df = processor.get_head_to_head(match.home_team, match.away_team)
            h2h_data = h2h_df.to_dict('records') if not h2h_df.empty else []
        finally:
            processor.close()

        return jsonify({
            'code': 200,
            'data': {
                'match': match.to_dict(),
                'prediction': prediction,
                'head_to_head': h2h_data,
                'charts': {
                    'probability_pie': {
                        'labels': ['主胜', '平局', '客胜'],
                        'values': [
                            prediction['home_win_prob'],
                            prediction['draw_prob'],
                            prediction['away_win_prob'],
                        ],
                    },
                },
            },
            'disclaimer': DISCLAIMER,
        })
    except Exception as e:
        logger.error(f"获取预测失败: {e}")
        return jsonify({'code': 500, 'message': '服务器内部错误'}), 500
    finally:
        db.close()


@app.route('/api/matches/<match_id>/odds', methods=['GET'])
def get_match_odds(match_id):
    """获取指定比赛的赔率历史变化"""
    bookmaker = request.args.get('bookmaker', None)

    db = SessionLocal()
    try:
        match = db.query(Match).filter_by(match_id=match_id).first()
        if not match:
            return jsonify({'code': 404, 'message': '比赛不存在'}), 404

        query = db.query(Odds).filter(Odds.match_id == match_id)
        if bookmaker:
            query = query.filter(Odds.bookmaker == bookmaker)

        odds_records = query.order_by(Odds.recorded_at).all()

        # 按博彩公司分组组织时间序列
        time_series = {}
        for o in odds_records:
            bm = o.bookmaker
            if bm not in time_series:
                time_series[bm] = []
            time_series[bm].append(o.to_dict())

        # 可用的博彩公司列表
        available_bookmakers = list(time_series.keys())

        return jsonify({
            'code': 200,
            'data': {
                'match_id': match_id,
                'available_bookmakers': available_bookmakers,
                'time_series': time_series,
                'charts': {
                    'odds_trend': {
                        'description': '赔率走势折线图数据',
                        'series': time_series,
                    },
                },
            },
        })
    except Exception as e:
        logger.error(f"获取赔率失败: {e}")
        return jsonify({'code': 500, 'message': '服务器内部错误'}), 500
    finally:
        db.close()


@app.route('/api/model/info', methods=['GET'])
def get_model_info():
    """获取模型状态信息"""
    predictor = get_predictor()
    info = predictor.get_model_info()
    return jsonify({
        'code': 200,
        'data': info,
    })


@app.route('/api/history/accuracy', methods=['GET'])
def get_history_accuracy():
    """获取历史预测准确率统计"""
    db = SessionLocal()
    try:
        # 查询已有结果的比赛及其预测
        finished_matches = db.query(Match).filter(
            Match.result.isnot(None),
            Match.status == 'finished'
        ).all()

        total = 0
        correct = 0
        by_model = {}

        for match in finished_matches:
            preds = db.query(Prediction).filter_by(match_id=match.match_id).all()
            for pred in preds:
                model = pred.model_name
                if model not in by_model:
                    by_model[model] = {'total': 0, 'correct': 0}
                by_model[model]['total'] += 1
                total += 1

                if pred.recommended == match.result:
                    by_model[model]['correct'] += 1
                    correct += 1

        accuracy_by_model = {}
        for model, stats in by_model.items():
            accuracy_by_model[model] = {
                'total': stats['total'],
                'correct': stats['correct'],
                'accuracy': round(stats['correct'] / stats['total'], 4) if stats['total'] > 0 else 0,
            }

        return jsonify({
            'code': 200,
            'data': {
                'overall': {
                    'total': total,
                    'correct': correct,
                    'accuracy': round(correct / total, 4) if total > 0 else 0,
                },
                'by_model': accuracy_by_model,
            },
        })
    except Exception as e:
        logger.error(f"获取准确率统计失败: {e}")
        return jsonify({'code': 500, 'message': '服务器内部错误'}), 500
    finally:
        db.close()


# ==================== 竞彩足球接口 ====================

@app.route('/api/jingcai/today', methods=['GET'])
def get_jingcai_today():
    """获取今日竞彩赛事列表 + 预测"""
    date_str = request.args.get('date')

    db = SessionLocal()
    try:
        if date_str:
            target = datetime.strptime(date_str, '%Y-%m-%d')
        else:
            target = datetime.now()

        day_start = target.replace(hour=0, minute=0, second=0, microsecond=0)
        day_end = day_start + timedelta(days=1)

        jc_matches = db.query(Match).filter(
            Match.match_id.like('jc_%'),
            Match.match_time >= day_start,
            Match.match_time < day_end,
        ).order_by(Match.match_time).all()

        result = []
        predictor = get_predictor()

        for m in jc_matches:
            match_data = m.to_dict()

            # 附加预测
            if predictor.is_ready:
                pred = predictor.predict(
                    m.match_id, m.home_team, m.away_team, m.league
                )
                match_data['prediction'] = {
                    'home_win_prob': pred['home_win_prob'],
                    'draw_prob': pred['draw_prob'],
                    'away_win_prob': pred['away_win_prob'],
                    'recommended': pred.get('recommended_cn', pred['recommended']),
                    'confidence': pred['confidence'],
                }

            # 附加伤停摘要
            injuries = db.query(InjuryInfo).filter(
                InjuryInfo.match_id == m.match_id
            ).all()
            home_inj = [i for i in injuries if i.team == m.home_team]
            away_inj = [i for i in injuries if i.team == m.away_team]
            match_data['injuries'] = {
                'home_count': len(home_inj),
                'away_count': len(away_inj),
                'home_players': [i.player_name for i in home_inj],
                'away_players': [i.player_name for i in away_inj],
            }

            result.append(match_data)

        return jsonify({
            'code': 200,
            'data': result,
            'total': len(result),
            'date': target.strftime('%Y-%m-%d'),
            'disclaimer': DISCLAIMER,
        })
    except Exception as e:
        logger.error(f"获取竞彩赛事列表失败: {e}")
        return jsonify({'code': 500, 'message': '服务器内部错误'}), 500
    finally:
        db.close()


@app.route('/api/jingcai/<match_id>/detail', methods=['GET'])
def get_jingcai_detail(match_id):
    """获取竞彩比赛详情: 赔率走势 + 亚盘 + 伤停 + 预测"""
    db = SessionLocal()
    try:
        match = db.query(Match).filter_by(match_id=match_id).first()
        if not match:
            return jsonify({'code': 404, 'message': '比赛不存在'}), 404

        # 预测
        predictor = get_predictor()
        prediction = predictor.predict(
            match.match_id, match.home_team, match.away_team, match.league
        )

        # 从 match_id 提取 fixture_id
        fixture_id = match_id.replace('jc_', '') if match_id.startswith('jc_') else match_id

        # 欧赔走势
        eu_trends = db.query(OddsTrend).filter(
            OddsTrend.fixture_id == fixture_id,
            OddsTrend.odds_type == 'european',
        ).order_by(OddsTrend.recorded_at).all()

        eu_data = [t.to_dict() for t in eu_trends]

        # 亚盘数据
        asian_current = db.query(OddsTrend).filter(
            OddsTrend.fixture_id == fixture_id,
            OddsTrend.odds_type == 'asian',
        ).all()
        asian_initial = db.query(OddsTrend).filter(
            OddsTrend.fixture_id == fixture_id,
            OddsTrend.odds_type == 'asian_initial',
        ).all()

        asian_data = {
            'current': [t.to_dict() for t in asian_current],
            'initial': [t.to_dict() for t in asian_initial],
        }

        # 伤停信息
        injuries = db.query(InjuryInfo).filter(
            InjuryInfo.fixture_id == fixture_id,
        ).all()

        injury_data = {
            'home': [],
            'away': [],
        }
        for inj in injuries:
            entry = {
                'player_name': inj.player_name,
                'injury_type': inj.injury_type,
                'reason': inj.reason,
                'position': inj.position,
                'importance': inj.importance,
            }
            if inj.team == match.home_team:
                injury_data['home'].append(entry)
            else:
                injury_data['away'].append(entry)

        # 历史交锋
        processor = DataProcessor()
        try:
            h2h_df = processor.get_head_to_head(match.home_team, match.away_team)
            h2h_data = h2h_df.to_dict('records') if not h2h_df.empty else []
        finally:
            processor.close()

        return jsonify({
            'code': 200,
            'data': {
                'match': match.to_dict(),
                'prediction': prediction,
                'odds_trend': {
                    'european': eu_data,
                    'total_points': len(eu_data),
                },
                'asian_handicap': asian_data,
                'injuries': injury_data,
                'head_to_head': h2h_data,
                'charts': {
                    'probability_pie': {
                        'labels': ['主胜', '平局', '客胜'],
                        'values': [
                            prediction['home_win_prob'],
                            prediction['draw_prob'],
                            prediction['away_win_prob'],
                        ],
                    },
                    'odds_trend_line': {
                        'description': '欧赔走势折线图',
                        'points': len(eu_data),
                    },
                },
            },
            'disclaimer': DISCLAIMER,
        })
    except Exception as e:
        logger.error(f"获取竞彩比赛详情失败: {e}")
        return jsonify({'code': 500, 'message': '服务器内部错误'}), 500
    finally:
        db.close()


# ==================== 胜负彩(14场)接口 ====================

RESULT_CN_MAP = {'home_win': '胜', 'draw': '平', 'away_win': '负'}


@app.route('/api/sfc/current', methods=['GET'])
def get_sfc_current():
    """获取最新一期胜负彩赛事 + 预测"""
    db = SessionLocal()
    try:
        # 取最新期号
        latest = db.query(Match.issue_number).filter(
            Match.game_type == 'sfc',
            Match.issue_number.isnot(None),
        ).order_by(Match.issue_number.desc()).first()

        if not latest or not latest[0]:
            return jsonify({'code': 404, 'message': '暂无胜负彩数据，请先采集: python main.py sfc'}), 404

        issue = latest[0]

        sfc_matches = db.query(Match).filter(
            Match.game_type == 'sfc',
            Match.issue_number == issue,
        ).order_by(Match.match_time).all()

        result = []
        predictor = get_predictor()
        recommendations = []

        for i, m in enumerate(sfc_matches):
            match_data = m.to_dict()
            match_data['cid'] = i + 1

            if predictor.is_ready:
                pred = predictor.predict(
                    m.match_id, m.home_team, m.away_team, m.league
                )
                rec_cn = RESULT_CN_MAP.get(pred['recommended'], pred['recommended'])
                recommendations.append(rec_cn)
                match_data['prediction'] = {
                    'home_win_prob': pred['home_win_prob'],
                    'draw_prob': pred['draw_prob'],
                    'away_win_prob': pred['away_win_prob'],
                    'recommended': rec_cn,
                    'confidence': pred['confidence'],
                }
            else:
                recommendations.append('?')

            result.append(match_data)

        summary = ','.join(recommendations)

        return jsonify({
            'code': 200,
            'data': {
                'issue': issue,
                'matches': result,
                'total': len(result),
                'prediction_summary': summary,
            },
            'disclaimer': DISCLAIMER,
        })
    except Exception as e:
        logger.error(f"获取胜负彩数据失败: {e}")
        return jsonify({'code': 500, 'message': '服务器内部错误'}), 500
    finally:
        db.close()


@app.route('/api/sfc/<issue>/predict', methods=['GET'])
def get_sfc_predict(issue):
    """预测指定期号的胜负彩全部14场"""
    db = SessionLocal()
    try:
        sfc_matches = db.query(Match).filter(
            Match.game_type == 'sfc',
            Match.issue_number == issue,
        ).order_by(Match.match_time).all()

        if not sfc_matches:
            return jsonify({'code': 404, 'message': f'未找到第{issue}期胜负彩数据'}), 404

        predictor = get_predictor()
        if not predictor.is_ready:
            return jsonify({'code': 503, 'message': '预测模型未就绪，请先训练模型'}), 503

        result = []
        recommendations = []

        for i, m in enumerate(sfc_matches):
            pred = predictor.predict(
                m.match_id, m.home_team, m.away_team, m.league
            )
            rec_cn = RESULT_CN_MAP.get(pred['recommended'], pred['recommended'])
            recommendations.append(rec_cn)

            # 历史交锋
            processor = DataProcessor()
            try:
                h2h_df = processor.get_head_to_head(m.home_team, m.away_team)
                h2h_data = h2h_df.to_dict('records') if not h2h_df.empty else []
            finally:
                processor.close()

            result.append({
                'cid': i + 1,
                'match': m.to_dict(),
                'prediction': {
                    'home_win_prob': pred['home_win_prob'],
                    'draw_prob': pred['draw_prob'],
                    'away_win_prob': pred['away_win_prob'],
                    'recommended': rec_cn,
                    'confidence': pred['confidence'],
                    'model_name': pred['model_name'],
                },
                'head_to_head': h2h_data,
            })

        summary = ','.join(recommendations)

        return jsonify({
            'code': 200,
            'data': {
                'issue': issue,
                'matches': result,
                'total': len(result),
                'prediction_summary': summary,
            },
            'disclaimer': DISCLAIMER,
        })
    except Exception as e:
        logger.error(f"获取胜负彩预测失败: {e}")
        return jsonify({'code': 500, 'message': '服务器内部错误'}), 500
    finally:
        db.close()


@app.errorhandler(404)
def not_found(e):
    return jsonify({'code': 404, 'message': '接口不存在'}), 404


@app.errorhandler(500)
def server_error(e):
    return jsonify({'code': 500, 'message': '服务器内部错误'}), 500


def create_app():
    """创建并配置Flask应用"""
    init_db()
    return app
