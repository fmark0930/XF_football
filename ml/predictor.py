"""
预测服务模块
加载训练好的模型，对新比赛进行预测
"""
import os
import logging

import numpy as np
import joblib

from config.settings import MODEL_DIR, DEFAULT_MODEL
from ml.features import FeatureEngineer
from ml.trainer import LABEL_NAMES, LABEL_NAMES_CN

logger = logging.getLogger(__name__)


class Predictor:
    """预测服务"""

    def __init__(self):
        self.models = {}
        self.scaler = None
        self.feature_names = []
        self.is_ready = False
        self._load()

    def _load(self):
        """加载模型和预处理器"""
        try:
            scaler_path = os.path.join(MODEL_DIR, 'scaler.pkl')
            features_path = os.path.join(MODEL_DIR, 'feature_names.pkl')

            if not os.path.exists(scaler_path):
                logger.warning("模型文件不存在，预测服务未就绪。请先训练模型。")
                return

            self.scaler = joblib.load(scaler_path)
            self.feature_names = joblib.load(features_path)

            for name in ['logistic', 'random_forest', 'xgboost', 'neural_network']:
                model_path = os.path.join(MODEL_DIR, f'{name}.pkl')
                if os.path.exists(model_path):
                    self.models[name] = joblib.load(model_path)

            if self.models:
                self.is_ready = True
                logger.info(f"预测服务就绪，已加载 {len(self.models)} 个模型")
            else:
                logger.warning("未找到任何训练好的模型")
        except Exception as e:
            logger.error(f"加载模型失败: {e}")

    def predict(self, match_id, home_team, away_team, league, model_name=None):
        """
        预测单场比赛结果

        参数:
            match_id: 比赛ID
            home_team: 主队名称
            away_team: 客队名称
            league: 联赛名称
            model_name: 指定模型名称，默认使用配置中的模型

        返回:
            dict: 预测结果
        """
        if not self.is_ready:
            logger.error("预测服务未就绪")
            return self._default_prediction()

        # 构建特征
        fe = FeatureEngineer()
        try:
            features = fe.build_features_for_match(match_id, home_team, away_team, league)
        finally:
            fe.close()

        # 确保特征顺序一致
        feature_vector = []
        for fname in self.feature_names:
            feature_vector.append(features.get(fname, 0.0))

        X = np.array([feature_vector])
        X_scaled = self.scaler.transform(X)

        if model_name is None:
            model_name = DEFAULT_MODEL

        if model_name == 'ensemble':
            return self._ensemble_predict(X_scaled, match_id)
        elif model_name in self.models:
            return self._single_predict(X_scaled, model_name, match_id)
        else:
            logger.warning(f"未知模型: {model_name}，使用集成预测")
            return self._ensemble_predict(X_scaled, match_id)

    def _single_predict(self, X_scaled, model_name, match_id):
        """单模型预测"""
        model = self.models[model_name]
        proba = model.predict_proba(X_scaled)[0]

        home_win_prob = float(proba[0])
        draw_prob = float(proba[1])
        away_win_prob = float(proba[2])

        recommended_idx = int(np.argmax(proba))
        confidence = float(np.max(proba))

        return {
            'match_id': match_id,
            'model_name': model_name,
            'home_win_prob': round(home_win_prob, 4),
            'draw_prob': round(draw_prob, 4),
            'away_win_prob': round(away_win_prob, 4),
            'recommended': LABEL_NAMES[recommended_idx],
            'recommended_cn': LABEL_NAMES_CN[recommended_idx],
            'confidence': round(confidence, 4),
        }

    def _ensemble_predict(self, X_scaled, match_id):
        """
        集成预测（加权投票）
        权重可根据各模型历史表现动态调整
        """
        weights = {
            'logistic': 0.15,
            'random_forest': 0.30,
            'xgboost': 0.35,
            'neural_network': 0.20,
        }

        total_proba = np.zeros(3)
        total_weight = 0

        for name, model in self.models.items():
            w = weights.get(name, 0.25)
            proba = model.predict_proba(X_scaled)[0]
            total_proba += proba * w
            total_weight += w

        if total_weight > 0:
            total_proba /= total_weight

        home_win_prob = float(total_proba[0])
        draw_prob = float(total_proba[1])
        away_win_prob = float(total_proba[2])

        recommended_idx = int(np.argmax(total_proba))
        confidence = float(np.max(total_proba))

        return {
            'match_id': match_id,
            'model_name': 'ensemble',
            'home_win_prob': round(home_win_prob, 4),
            'draw_prob': round(draw_prob, 4),
            'away_win_prob': round(away_win_prob, 4),
            'recommended': LABEL_NAMES[recommended_idx],
            'recommended_cn': LABEL_NAMES_CN[recommended_idx],
            'confidence': round(confidence, 4),
            'sub_models': list(self.models.keys()),
        }

    @staticmethod
    def _default_prediction():
        """模型未就绪时的默认预测（均匀分布）"""
        return {
            'match_id': None,
            'model_name': 'default',
            'home_win_prob': 0.3333,
            'draw_prob': 0.3333,
            'away_win_prob': 0.3334,
            'recommended': 'unknown',
            'recommended_cn': '数据不足',
            'confidence': 0.3334,
        }

    def predict_batch(self, matches):
        """
        批量预测

        参数:
            matches: list of dict, 每个dict包含 match_id, home_team, away_team, league

        返回:
            list of dict: 预测结果列表
        """
        results = []
        for m in matches:
            result = self.predict(
                match_id=m['match_id'],
                home_team=m['home_team'],
                away_team=m['away_team'],
                league=m['league'],
            )
            results.append(result)
        return results

    def get_model_info(self):
        """获取当前加载的模型信息"""
        info = {
            'is_ready': self.is_ready,
            'loaded_models': list(self.models.keys()),
            'feature_count': len(self.feature_names),
            'default_model': DEFAULT_MODEL,
        }

        # 读取训练信息
        info_path = os.path.join(MODEL_DIR, 'train_info.pkl')
        if os.path.exists(info_path):
            train_info = joblib.load(info_path)
            info['last_trained'] = train_info.get('timestamp')

        return info
