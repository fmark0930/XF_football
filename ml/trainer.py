"""
模型训练模块
支持以下算法：
1. 逻辑回归（基线模型）
2. 随机森林
3. XGBoost
4. BP神经网络
5. 集成模型（加权投票）
"""
import os
import logging
from datetime import datetime

import numpy as np
import joblib
from sklearn.linear_model import LogisticRegression
from sklearn.ensemble import RandomForestClassifier
from sklearn.neural_network import MLPClassifier
from sklearn.model_selection import TimeSeriesSplit
from sklearn.metrics import accuracy_score, classification_report, roc_auc_score
from sklearn.preprocessing import StandardScaler

try:
    from xgboost import XGBClassifier
    HAS_XGBOOST = True
except ImportError:
    HAS_XGBOOST = False

from config.settings import MODEL_DIR
from ml.features import FeatureEngineer

logger = logging.getLogger(__name__)

# 标签含义
LABEL_NAMES = {0: 'home_win', 1: 'draw', 2: 'away_win'}
LABEL_NAMES_CN = {0: '主胜', 1: '平局', 2: '客胜'}


class ModelTrainer:
    """模型训练器"""

    def __init__(self):
        self.scaler = StandardScaler()
        self.models = {}
        self.feature_names = []
        self.is_fitted = False

    def _build_models(self):
        """构建所有候选模型"""
        models = {
            'logistic': LogisticRegression(
                max_iter=1000,
                solver='lbfgs',
                C=1.0,
                random_state=42,
            ),
            'random_forest': RandomForestClassifier(
                n_estimators=200,
                max_depth=10,
                min_samples_split=5,
                min_samples_leaf=2,
                random_state=42,
                n_jobs=-1,
            ),
            'neural_network': MLPClassifier(
                hidden_layer_sizes=(128, 64, 32),
                activation='relu',
                solver='adam',
                max_iter=500,
                early_stopping=True,
                validation_fraction=0.1,
                random_state=42,
            ),
        }

        if HAS_XGBOOST:
            models['xgboost'] = XGBClassifier(
                n_estimators=200,
                max_depth=6,
                learning_rate=0.1,
                subsample=0.8,
                colsample_bytree=0.8,
                eval_metric='mlogloss',
                random_state=42,
            )
        else:
            logger.warning("XGBoost 未安装，跳过该模型")

        return models

    def train(self, X=None, y=None):
        """
        训练所有模型

        参数:
            X: 特征矩阵，若为None则自动构建
            y: 标签数组
        """
        if X is None or y is None:
            logger.info("从数据库构建训练数据集...")
            fe = FeatureEngineer()
            try:
                X, y, self.feature_names = fe.build_training_dataset()
            finally:
                fe.close()

        if len(X) == 0:
            logger.error("训练数据为空，无法训练模型")
            return

        logger.info(f"开始训练，样本数: {len(X)}, 特征数: {X.shape[1]}")

        # 标准化
        X_scaled = self.scaler.fit_transform(X)

        # 构建模型
        self.models = self._build_models()

        # 时间序列交叉验证
        tscv = TimeSeriesSplit(n_splits=5)
        results = {}

        for name, model in self.models.items():
            logger.info(f"训练模型: {name}")
            cv_scores = []

            for fold, (train_idx, test_idx) in enumerate(tscv.split(X_scaled)):
                X_train, X_test = X_scaled[train_idx], X_scaled[test_idx]
                y_train, y_test = y[train_idx], y[test_idx]

                model.fit(X_train, y_train)
                y_pred = model.predict(X_test)
                score = accuracy_score(y_test, y_pred)
                cv_scores.append(score)

            avg_score = np.mean(cv_scores)
            results[name] = avg_score
            logger.info(f"  {name} 平均准确率: {avg_score:.4f}")

            # 使用全部数据重新训练
            model.fit(X_scaled, y)

        # 最终评估
        self._print_evaluation(X_scaled, y, results)

        self.is_fitted = True
        return results

    def _print_evaluation(self, X, y, cv_results):
        """打印模型评估报告"""
        logger.info("=" * 60)
        logger.info("模型评估报告")
        logger.info("=" * 60)

        for name, model in self.models.items():
            y_pred = model.predict(X)
            y_proba = model.predict_proba(X)

            logger.info(f"\n--- {name} ---")
            logger.info(f"交叉验证准确率: {cv_results[name]:.4f}")
            logger.info(f"训练集准确率: {accuracy_score(y, y_pred):.4f}")

            try:
                auc = roc_auc_score(y, y_proba, multi_class='ovr', average='weighted')
                logger.info(f"ROC-AUC (加权): {auc:.4f}")
            except Exception:
                pass

            report = classification_report(
                y, y_pred,
                target_names=['主胜', '平局', '客胜'],
                output_dict=False
            )
            logger.info(f"\n{report}")

    def save_models(self):
        """保存所有训练好的模型"""
        if not self.is_fitted:
            logger.error("模型尚未训练，无法保存")
            return

        timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')

        # 保存 scaler
        scaler_path = os.path.join(MODEL_DIR, 'scaler.pkl')
        joblib.dump(self.scaler, scaler_path)

        # 保存每个模型
        for name, model in self.models.items():
            model_path = os.path.join(MODEL_DIR, f'{name}.pkl')
            joblib.dump(model, model_path)
            logger.info(f"模型已保存: {model_path}")

        # 保存特征名
        features_path = os.path.join(MODEL_DIR, 'feature_names.pkl')
        joblib.dump(self.feature_names, features_path)

        # 保存训练信息
        info = {
            'timestamp': timestamp,
            'models': list(self.models.keys()),
            'feature_count': len(self.feature_names),
        }
        info_path = os.path.join(MODEL_DIR, 'train_info.pkl')
        joblib.dump(info, info_path)

        logger.info(f"所有模型保存完毕: {MODEL_DIR}")

    def load_models(self):
        """加载已保存的模型"""
        try:
            self.scaler = joblib.load(os.path.join(MODEL_DIR, 'scaler.pkl'))
            self.feature_names = joblib.load(os.path.join(MODEL_DIR, 'feature_names.pkl'))

            self.models = {}
            for name in ['logistic', 'random_forest', 'xgboost', 'neural_network']:
                model_path = os.path.join(MODEL_DIR, f'{name}.pkl')
                if os.path.exists(model_path):
                    self.models[name] = joblib.load(model_path)
                    logger.info(f"已加载模型: {name}")

            self.is_fitted = True
            logger.info(f"成功加载 {len(self.models)} 个模型")
        except FileNotFoundError as e:
            logger.error(f"模型文件未找到: {e}")
            self.is_fitted = False
