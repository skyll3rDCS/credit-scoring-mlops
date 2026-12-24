"""Схема данных клиента без зависимостей: ее импортирует и сервис инференса,
в образе которого нет pandas."""

TARGET = "default_payment_next_month"
TARGET_ALIASES = {
    "default.payment.next.month": TARGET,
    "default payment next month": TARGET,
    "DEFAULT_PAYMENT_NEXT_MONTH": TARGET,
    "Default_Payment_Next_Month": TARGET,
    "Y": TARGET,
}

PAY_STATUS_COLS = ["PAY_0", "PAY_2", "PAY_3", "PAY_4", "PAY_5", "PAY_6"]
BILL_COLS = [f"BILL_AMT{i}" for i in range(1, 7)]
PAY_AMT_COLS = [f"PAY_AMT{i}" for i in range(1, 7)]

RAW_FEATURES = [
    "LIMIT_BAL",
    "SEX",
    "EDUCATION",
    "MARRIAGE",
    "AGE",
    *PAY_STATUS_COLS,
    *BILL_COLS,
    *PAY_AMT_COLS,
]

CATEGORICAL_FEATURES = ["SEX", "EDUCATION", "MARRIAGE", "age_bin"]
NUMERIC_FEATURES = [
    "LIMIT_BAL",
    "AGE",
    *PAY_STATUS_COLS,
    *BILL_COLS,
    *PAY_AMT_COLS,
    "pay_status_mean",
    "pay_status_max",
    "n_late_payments",
    "bill_amt_mean",
    "bill_amt_std",
    "pay_amt_mean",
    "utilization",
    "payment_ratio",
    "bill_trend",
]
MODEL_FEATURES = NUMERIC_FEATURES + CATEGORICAL_FEATURES
REQUIRED_RAW_COLUMNS = RAW_FEATURES + [TARGET]

AGE_BINS = [0, 25, 35, 45, 55, 200]
AGE_LABELS = ["<25", "25-34", "35-44", "45-54", "55+"]
