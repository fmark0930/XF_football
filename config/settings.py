"""
项目配置文件
"""
import os

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# ==================== 数据库配置 ====================
DATABASE = {
    'engine': 'mysql',
    'host': os.getenv('DB_HOST', 'localhost'),
    'port': int(os.getenv('DB_PORT', 3306)),
    'user': os.getenv('DB_USER', 'root'),
    'password': os.getenv('DB_PASSWORD', 'root'),
    'name': os.getenv('DB_NAME', 'football'),
    'charset': 'utf8mb4',
}
SQLALCHEMY_DATABASE_URI = (
    f"mysql+pymysql://{DATABASE['user']}:{DATABASE['password']}"
    f"@{DATABASE['host']}:{DATABASE['port']}/{DATABASE['name']}"
    f"?charset={DATABASE['charset']}"
)

# ==================== Redis 配置 ====================
REDIS_HOST = os.getenv('REDIS_HOST', 'localhost')
REDIS_PORT = int(os.getenv('REDIS_PORT', 6379))
REDIS_DB = int(os.getenv('REDIS_DB', 0))
REDIS_URL = f"redis://{REDIS_HOST}:{REDIS_PORT}/{REDIS_DB}"

# ==================== Celery 配置 ====================
CELERY_BROKER_URL = REDIS_URL
CELERY_RESULT_BACKEND = REDIS_URL
CELERY_TIMEZONE = 'Asia/Shanghai'

# ==================== 数据源API配置 ====================
# Sportmonks API（首选）
SPORTMONKS_API_KEY = os.getenv('SPORTMONKS_API_KEY', '')
SPORTMONKS_BASE_URL = 'https://api.sportmonks.com/v3/football'

# 备选：自定义数据源
DATA_SOURCE_URL = os.getenv('DATA_SOURCE_URL', '')

# ==================== 模型配置 ====================
MODEL_DIR = os.path.join(BASE_DIR, 'trained_models')
os.makedirs(MODEL_DIR, exist_ok=True)

# 默认使用的模型类型: logistic, random_forest, xgboost, neural_network, ensemble
DEFAULT_MODEL = 'ensemble'

# ==================== Flask 配置 ====================
FLASK_HOST = '0.0.0.0'
FLASK_PORT = 5000
FLASK_DEBUG = os.getenv('FLASK_DEBUG', 'True').lower() == 'true'
SECRET_KEY = os.getenv('SECRET_KEY', 'dev-secret-key-change-in-production')

# ==================== 爬虫配置 ====================
SCRAPER_USER_AGENT = (
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
    'AppleWebKit/537.36 (KHTML, like Gecko) '
    'Chrome/120.0.0.0 Safari/537.36'
)
SCRAPER_REQUEST_DELAY = 2  # 请求间隔（秒）
SCRAPER_MAX_RETRIES = 3

# ==================== 日志配置 ====================
LOG_DIR = os.path.join(BASE_DIR, 'logs')
os.makedirs(LOG_DIR, exist_ok=True)
LOG_LEVEL = os.getenv('LOG_LEVEL', 'INFO')
