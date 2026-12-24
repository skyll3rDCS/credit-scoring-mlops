"""Контракт JSON для API"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

PAY_STATUS = {"ge": -2, "le": 9}
AMOUNT = {"ge": -1_000_000_000, "le": 1_000_000_000}


class ClientFeatures(BaseModel):
    model_config = ConfigDict(extra="forbid")

    LIMIT_BAL: float = Field(..., gt=0, le=1e8, examples=[20000])
    SEX: int = Field(..., ge=1, le=2, examples=[2])
    EDUCATION: int = Field(..., ge=0, le=6, examples=[2])
    MARRIAGE: int = Field(..., ge=0, le=3, examples=[1])
    AGE: int = Field(..., ge=18, le=100, examples=[24])
    PAY_0: int = Field(..., **PAY_STATUS, examples=[2])
    PAY_2: int = Field(..., **PAY_STATUS, examples=[2])
    PAY_3: int = Field(..., **PAY_STATUS, examples=[-1])
    PAY_4: int = Field(..., **PAY_STATUS, examples=[-1])
    PAY_5: int = Field(..., **PAY_STATUS, examples=[-2])
    PAY_6: int = Field(..., **PAY_STATUS, examples=[-2])
    BILL_AMT1: float = Field(..., **AMOUNT, examples=[3913])
    BILL_AMT2: float = Field(..., **AMOUNT, examples=[3102])
    BILL_AMT3: float = Field(..., **AMOUNT, examples=[689])
    BILL_AMT4: float = Field(..., **AMOUNT, examples=[0])
    BILL_AMT5: float = Field(..., **AMOUNT, examples=[0])
    BILL_AMT6: float = Field(..., **AMOUNT, examples=[0])
    PAY_AMT1: float = Field(..., ge=0, le=1e9, examples=[0])
    PAY_AMT2: float = Field(..., ge=0, le=1e9, examples=[689])
    PAY_AMT3: float = Field(..., ge=0, le=1e9, examples=[0])
    PAY_AMT4: float = Field(..., ge=0, le=1e9, examples=[0])
    PAY_AMT5: float = Field(..., ge=0, le=1e9, examples=[0])
    PAY_AMT6: float = Field(..., ge=0, le=1e9, examples=[0])


class PredictRequest(ClientFeatures):
    client_id: str | None = Field(
        None, max_length=128, description="Идентификатор клиента для A/B-группы"
    )

    def features(self) -> dict:
        return self.model_dump(exclude={"client_id"})


class Prediction(BaseModel):
    request_id: str
    prediction: int = Field(..., description="1 - дефолт в следующем месяце, 0 - нет")
    probability: float = Field(..., description="Оценка P(default)")
    model_version: str
    variant: str = Field(..., description="Группа A/B-теста: A или B")
    cached: bool = False


class BatchRequest(BaseModel):
    records: list[PredictRequest] = Field(..., min_length=1, max_length=1000)


class BatchPrediction(BaseModel):
    predictions: list[Prediction]


class Health(BaseModel):
    status: str


class Readiness(BaseModel):
    status: str
    model_loaded: bool
    cache_enabled: bool
    cache_available: bool


class ModelInfo(BaseModel):
    app_version: str
    deployment_track: str
    ab_traffic_share_b: float
    models: dict[str, dict]
