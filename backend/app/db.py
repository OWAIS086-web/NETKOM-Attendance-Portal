from datetime import date, datetime

from sqlalchemy import (JSON, Date, DateTime, Float, ForeignKey, LargeBinary, String,
                        UniqueConstraint, create_engine, event)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker

from .config import DATABASE_URL

is_sqlite = DATABASE_URL.startswith("sqlite")
engine = create_engine(DATABASE_URL, pool_pre_ping=True,
                       connect_args={"check_same_thread": False, "timeout": 30} if is_sqlite else {})

if is_sqlite:
    @event.listens_for(engine, "connect")
    def _pragmas(conn, _):
        cur = conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA journal_mode=WAL")
        cur.close()

SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(80), unique=True)
    password_hash: Mapped[str] = mapped_column(String(300))


class Person(Base):
    __tablename__ = "people"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), index=True)
    employee_code: Mapped[str | None] = mapped_column(String(50), nullable=True)
    # "inside" = office worker: face only, no PPE check. "outside" = site worker: face + PPE.
    work_location: Mapped[str] = mapped_column(String(10), default="outside", server_default="outside")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    embeddings = relationship("Embedding", cascade="all, delete-orphan", passive_deletes=True)
    photo = relationship("PersonPhoto", cascade="all, delete-orphan", passive_deletes=True, uselist=False)
    attendance = relationship("Attendance", cascade="all, delete-orphan", passive_deletes=True)


class Embedding(Base):
    __tablename__ = "embeddings"
    __table_args__ = {"sqlite_autoincrement": True}  # ids are never reused (cache check relies on it)
    id: Mapped[int] = mapped_column(primary_key=True)
    person_id: Mapped[int] = mapped_column(ForeignKey("people.id", ondelete="CASCADE"), index=True)
    vec: Mapped[bytes] = mapped_column(LargeBinary)


class PersonPhoto(Base):
    """Small face thumbnail (JPEG) shown in the HR portal."""
    __tablename__ = "person_photos"
    person_id: Mapped[int] = mapped_column(ForeignKey("people.id", ondelete="CASCADE"), primary_key=True)
    jpeg: Mapped[bytes] = mapped_column(LargeBinary)


class Attendance(Base):
    __tablename__ = "attendance"
    __table_args__ = (UniqueConstraint("person_id", "day", name="uq_person_day"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    person_id: Mapped[int] = mapped_column(ForeignKey("people.id", ondelete="CASCADE"), index=True)
    day: Mapped[date] = mapped_column(Date, index=True)
    check_in: Mapped[datetime] = mapped_column(DateTime)
    source: Mapped[str] = mapped_column(String(20), default="image")  # image | device | manual
    score: Mapped[float | None] = mapped_column(Float, nullable=True)
    ppe: Mapped[dict | None] = mapped_column(JSON, nullable=True)


WORK_LOCATIONS = ("inside", "outside")


def migrate() -> None:
    """Add columns introduced after the first release (create_all does not alter tables)."""
    from sqlalchemy import inspect, text
    cols = {c["name"] for c in inspect(engine).get_columns("people")}
    if "work_location" not in cols:
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE people ADD COLUMN work_location VARCHAR(10) NOT NULL DEFAULT 'outside'"))


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
