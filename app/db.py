import os
from datetime import datetime, timezone, timedelta
from datetime import date as Date
from sqlalchemy import create_engine, Date as SADate, String, Integer, ForeignKey, DateTime, UniqueConstraint, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

PP = timezone(timedelta(hours=7))  # Cambodia has no DST
URL = os.getenv("DATABASE_URL", "sqlite:///khmerbooks.db")
engine = create_engine(URL, connect_args={"check_same_thread": False} if URL.startswith("sqlite") else {})
Session = sessionmaker(engine, expire_on_commit=False)

def now(): return datetime.now(timezone.utc)

class Base(DeclarativeBase): pass

class Shop(Base):
    __tablename__ = "shops"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    owner_telegram_id: Mapped[int] = mapped_column(unique=True)
    api_key: Mapped[str] = mapped_column(String(64), unique=True)  # dashboard + ingest auth
    plan: Mapped[str] = mapped_column(String(20), default="free")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

class Consent(Base):
    __tablename__ = "consents"
    id: Mapped[int] = mapped_column(primary_key=True)
    shop_id: Mapped[int] = mapped_column(ForeignKey("shops.id"))
    scope: Mapped[str] = mapped_column(String(50))
    granted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

class PaymentEvent(Base):
    __tablename__ = "payment_events"
    __table_args__ = (UniqueConstraint("shop_id", "source", "external_ref"),)  # dedupe at DB level
    id: Mapped[int] = mapped_column(primary_key=True)
    shop_id: Mapped[int] = mapped_column(ForeignKey("shops.id"))
    source: Mapped[str] = mapped_column(String(30))
    external_ref: Mapped[str] = mapped_column(String(100))
    amount: Mapped[int] = mapped_column(Integer)  # minor units (x100) for KHR and USD
    currency: Mapped[str] = mapped_column(String(3))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

class Sale(Base):
    __tablename__ = "sales"
    id: Mapped[int] = mapped_column(primary_key=True)
    shop_id: Mapped[int] = mapped_column(ForeignKey("shops.id"), index=True)
    event_id: Mapped[int | None] = mapped_column(ForeignKey("payment_events.id"), nullable=True)
    amount: Mapped[int] = mapped_column(Integer)
    currency: Mapped[str] = mapped_column(String(3))
    method: Mapped[str] = mapped_column(String(10))  # khqr | cash
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)

class Product(Base):
    __tablename__ = "products"
    __table_args__ = (UniqueConstraint("shop_id", "name"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    shop_id: Mapped[int] = mapped_column(ForeignKey("shops.id"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    price: Mapped[int] = mapped_column(Integer)  # minor units, KHR
    stock_qty: Mapped[int] = mapped_column(Integer, default=0)
    low_stock_threshold: Mapped[int] = mapped_column(Integer, default=5)

class SaleItem(Base):
    __tablename__ = "sale_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    sale_id: Mapped[int] = mapped_column(ForeignKey("sales.id"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    qty: Mapped[int] = mapped_column(Integer)
    price: Mapped[int] = mapped_column(Integer)

class Invoice(Base):
    __tablename__ = "invoices"
    __table_args__ = (UniqueConstraint("shop_id", "number"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    shop_id: Mapped[int] = mapped_column(ForeignKey("shops.id"), index=True)
    sale_id: Mapped[int] = mapped_column(ForeignKey("sales.id"), unique=True)
    number: Mapped[str] = mapped_column(String(20))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

class VerificationRequest(Base):
    """Screenshot check. Raw image is never stored: only phash + extracted fields (data minimisation)."""
    __tablename__ = "verification_requests"
    id: Mapped[int] = mapped_column(primary_key=True)
    shop_id: Mapped[int] = mapped_column(ForeignKey("shops.id"), index=True)
    phash: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    amount: Mapped[int | None] = mapped_column(Integer, nullable=True)
    currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    reference: Mapped[str | None] = mapped_column(String(100), nullable=True)
    verdict: Mapped[str] = mapped_column(String(12))  # verified | review | suspicious
    reasons: Mapped[str] = mapped_column(Text, default="[]")  # JSON list of reason codes
    matched_event_id: Mapped[int | None] = mapped_column(ForeignKey("payment_events.id"), nullable=True)
    label: Mapped[str | None] = mapped_column(String(10), nullable=True)  # genuine | fake (merchant feedback)
    rules_version: Mapped[str] = mapped_column(String(10), default="r1")

class Expense(Base):
    """Receipt -> pending card -> confirmed expense. Raw image is not stored: only phash + fields + edit trail."""
    __tablename__ = "expenses"
    id: Mapped[int] = mapped_column(primary_key=True)
    shop_id: Mapped[int] = mapped_column(ForeignKey("shops.id"), index=True)
    phash: Mapped[str | None] = mapped_column(String(32), nullable=True)
    supplier: Mapped[str] = mapped_column(String(100), default="")
    date: Mapped[Date | None] = mapped_column(SADate, nullable=True)
    category: Mapped[str] = mapped_column(String(12), default="stock")
    currency: Mapped[str] = mapped_column(String(3), default="KHR")
    total: Mapped[int | None] = mapped_column(Integer, nullable=True)  # minor units (x100)
    status: Mapped[str] = mapped_column(String(10), default="pending")  # pending | confirmed | cancelled
    extracted: Mapped[str] = mapped_column(Text, default="{}")  # what OCR proposed
    edits: Mapped[str] = mapped_column(Text, default="[]")  # owner corrections (audit trail)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

class AuditLog(Base):
    __tablename__ = "audit_logs"
    id: Mapped[int] = mapped_column(primary_key=True)
    shop_id: Mapped[int | None] = mapped_column(nullable=True)
    action: Mapped[str] = mapped_column(String(40))
    detail: Mapped[str] = mapped_column(Text, default="")
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

def init(): Base.metadata.create_all(engine)
