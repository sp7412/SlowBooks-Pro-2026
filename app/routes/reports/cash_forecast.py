"""Scenario API; no journal changes, payment creation or external AI."""

from datetime import date, timedelta
from decimal import Decimal
from typing import Literal

from fastapi import Depends, HTTPException, Query
from pydantic import Field
from sqlalchemy.orm import Session

from app.database import get_db
from app.routes.reports._router import router
from app.schemas.common import StrictModel
from app.services.cash_forecast import forecast


class ManualCashEvent(StrictModel):
    date: date
    direction: Literal["inflow", "outflow"]
    amount: Decimal = Field(gt=0, max_digits=15, decimal_places=2)
    label: str = Field(min_length=1, max_length=150)


class ForecastRequest(StrictModel):
    days: int = Field(default=90, ge=1, le=180)
    reserve: Decimal = Field(default=0, ge=0, max_digits=15, decimal_places=2)
    receipt_delay_days: int = Field(default=14, ge=0, le=180)
    receipt_percent: int = Field(default=80, ge=0, le=100)
    events: list[ManualCashEvent] = Field(default_factory=list, max_length=200)


def _run(db: Session, params: ForecastRequest):
    today = date.today()
    keys = set()
    for event in params.events:
        if not today <= event.date <= today + timedelta(days=params.days):
            raise HTTPException(422, "Manual event is outside the forecast horizon")
        key = (
            event.date,
            event.direction,
            event.amount,
            event.label.strip().casefold(),
        )
        if key in keys:
            raise HTTPException(422, "Duplicate manual event; use distinct labels")
        keys.add(key)
    return forecast(db, today, params)


@router.get("/cash-forecast")
def cash_forecast(
    days: int = Query(90, ge=1, le=180),
    reserve: Decimal = Query(0, ge=0, max_digits=15, decimal_places=2),
    receipt_delay_days: int = Query(14, ge=0, le=180),
    receipt_percent: int = Query(80, ge=0, le=100),
    db: Session = Depends(get_db),
):
    return _run(
        db,
        ForecastRequest(
            days=days,
            reserve=reserve,
            receipt_delay_days=receipt_delay_days,
            receipt_percent=receipt_percent,
        ),
    )


@router.post("/cash-forecast")
def cash_forecast_scenario(params: ForecastRequest, db: Session = Depends(get_db)):
    return _run(db, params)
