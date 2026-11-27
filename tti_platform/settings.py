# tti_platform/tti_platform/settings.py
import os
from pathlib import Path
from dotenv import load_dotenv
import dj_database_url

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / '.env')

SECRET_KEY = os.environ.get('SECRET_KEY')
DEBUG = os.environ.get('DEBUG', 'False') == 'True'

hosts_string = os.environ.get('ALLOWED_HOSTS', 'localhost,127.0.0.1')
ALLOWED_HOSTS = hosts_string.split(',')

# Render sprcific
render_hostname = os.environ.get('RENDER_EXTERNAL_HOSTNAME')
if render_hostname:
    ALLOWED_HOSTS.append(render_hostname)

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'apps.accounts',
    'apps.core',
    'apps.cbt',
    'apps.people',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'tti_platform.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'tti_platform.wsgi.application'

LOGIN_URL = 'login'
AUTHENTICATION_BACKENDS = [
    'apps.accounts.backends.EUPBackend',
    'django.contrib.auth.backends.ModelBackend',  # kept as a safe fallback
]

# Render sets this automatically on every deploy. Worth confirming in your
# first deploy's logs that it's actually present — if it silently isn't,
# every IS_PRODUCTION check below would wrongly behave as dev.
IS_PRODUCTION = os.environ.get('RENDER') is not None

# Same DATABASE_URL drives dev and production — swapping Supabase for Render
# Postgres later is a value change in .env/Render's env vars, not a code change.
DATABASES = {
    'default': dj_database_url.parse(
        os.environ.get('DATABASE_URL'),
        conn_max_age=60 if IS_PRODUCTION else 0,
        ssl_require=True,
    )
}
if IS_PRODUCTION:
    DATABASES['default']['OPTIONS'] = {
        'sslmode': 'require',
        'connect_timeout': 10,
        'options': '-c default_transaction_isolation=read_committed',
    }

AUTH_USER_MODEL = 'accounts.TUser'

LOGIN_REDIRECT_URL = 'dashboard'
LOGOUT_REDIRECT_URL = '/'


LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'handlers': {'console': {'class': 'logging.StreamHandler'}},
    'loggers': {
        'django.request': {'handlers': ['console'], 'level': 'ERROR', 'propagate': False},
    },
}

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'UTC'
USE_I18N = True
USE_TZ = True

STATIC_URL = 'static/'
STATICFILES_DIRS = [BASE_DIR / 'static']
STATIC_ROOT = BASE_DIR / 'staticfiles'
STORAGES = {
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
    },
}

B2_BUCKET_NAME = os.environ.get('B2_BUCKET_NAME', '')
if B2_BUCKET_NAME:
    STORAGES["default"] = {
        "BACKEND": "storages.backends.s3.S3Storage",
        "OPTIONS": {
            "bucket_name": B2_BUCKET_NAME,
            "access_key": os.environ.get('B2_KEY_ID', ''),
            "secret_key": os.environ.get('B2_APPLICATION_KEY', ''),
            "endpoint_url": os.environ.get('B2_ENDPOINT_URL', ''),  # e.g. https://s3.eu-central-003.backblazeb2.com
            "region_name": os.environ.get('B2_REGION', ''),         # e.g. eu-central-003
            "signature_version": "s3v4",
            "querystring_auth": True,   # files stay private; links are signed
            "querystring_expire": 600,  # a link works for 10 minutes
            "file_overwrite": False,
            "default_acl": None,
        },
    }

EMAIL_ASYNC = os.environ.get('EMAIL_ASYNC', 'True') == 'True'
BREVO_API_KEY = os.environ.get('BREVO_API_KEY', '')
EMAIL_REPLY_TO = os.environ.get('EMAIL_REPLY_TO', '')
TIME_ZONE = 'Africa/Lagos'

ADMIN_NOTIFY_EMAIL = os.environ.get('ADMIN_NOTIFY_EMAIL', '')

# settings.py
PAYSTACK_SECRET_KEY = os.environ.get('PAYSTACK_SECRET_KEY', '')
PAYSTACK_PUBLIC_KEY = os.environ.get('PAYSTACK_PUBLIC_KEY', '')  # unused by hosted checkout; kept for later
PAYSTACK_BASE_URL = 'https://api.paystack.co'
ACCESS_GRACE_DAYS = 3


# Local disk only — fine for dev, doesn't persist across Render deploys.
# Deliberately not wiring real object storage yet (Supabase Storage, when
# ready); until then, no Assessment should be marked media_required=True
# in production, since an uploaded file could vanish on the next deploy.
MEDIA_URL = 'media/'
MEDIA_ROOT = BASE_DIR / 'media'

# Console backend in dev: emails print to the runserver terminal, zero setup.
# Set these four in Render's env once you have real SMTP (Brevo/Resend/etc.).
EMAIL_BACKEND = os.environ.get(
    'EMAIL_BACKEND',
    'django.core.mail.backends.filebased.EmailBackend' if DEBUG
    else 'django.core.mail.backends.smtp.EmailBackend'
)
EMAIL_FILE_PATH = BASE_DIR / 'sent_emails'
EMAIL_HOST = os.environ.get('EMAIL_HOST', '')
EMAIL_PORT = int(os.environ.get('EMAIL_PORT', 587))
EMAIL_HOST_USER = os.environ.get('EMAIL_HOST_USER', '')
EMAIL_HOST_PASSWORD = os.environ.get('EMAIL_HOST_PASSWORD', '')
EMAIL_USE_TLS = os.environ.get('EMAIL_USE_TLS', 'True') == 'True'
EMAIL_TIMEOUT = 10
DEFAULT_FROM_EMAIL = os.environ.get(
    'DEFAULT_FROM_EMAIL', 'Trustar Tech Institute <no-reply@trustartech.com.ng>'
)


# to be set in Render's Environment (single line), e.g. "Bank: ... | Account name: ... | Account no: ..."
INVOICE_PAYMENT_INSTRUCTIONS = os.environ.get('INVOICE_PAYMENT_INSTRUCTIONS', 'Contact Trustar for payment details.')

if IS_PRODUCTION:
    SECURE_SSL_REDIRECT = True
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
    SECURE_HSTS_SECONDS = 60 * 60 * 24 * 7  # one week to start; raise once confirmed stable
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_CONTENT_TYPE_NOSNIFF = True
    X_FRAME_OPTIONS = 'DENY'

# Set in Render's env (not .env) once the service exists and you know its
# actual .onrender.com subdomain, e.g.:
# https://trustartech.com.ng,https://trustar-main.onrender.com
csrf_origins_string = os.environ.get('CSRF_TRUSTED_ORIGINS', '')
CSRF_TRUSTED_ORIGINS = [o.strip() for o in csrf_origins_string.split(',') if o.strip()]