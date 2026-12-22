from datetime import date, datetime, time

from sqlalchemy import (JSON, Boolean, Date, DateTime, Float, ForeignKey, Index, Integer, LargeBinary, String,
                        Time, UniqueConstraint, create_engine, event)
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


class Site(Base):
    """A work location. With lat/lon set, WhatsApp attendance must come from inside radius_m."""
    __tablename__ = "sites"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    lat: Mapped[float | None] = mapped_column(Float, nullable=True)
    lon: Mapped[float | None] = mapped_column(Float, nullable=True)
    radius_m: Mapped[int] = mapped_column(Integer, default=200)
    shift_id: Mapped[int | None] = mapped_column(ForeignKey("shifts.id", ondelete="SET NULL"), nullable=True)
    proof: Mapped[str | None] = mapped_column(String(10), nullable=True)        # video | photo | None = default
    ppe_required: Mapped[list | None] = mapped_column(JSON, nullable=True)      # None = company default


class AppSetting(Base):
    """Company-wide settings edited in the portal (see rules.py)."""
    __tablename__ = "app_settings"
    key: Mapped[str] = mapped_column(String(50), primary_key=True)
    value: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class Shift(Base):
    """Working hours. end <= start means the shift runs past midnight (e.g. 20:00-06:00)."""
    __tablename__ = "shifts"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(60), unique=True)
    start: Mapped[time] = mapped_column(Time)
    end: Mapped[time] = mapped_column(Time)
    grace_min: Mapped[int] = mapped_column(Integer, default=10)          # late only after this
    overtime_after_min: Mapped[int] = mapped_column(Integer, default=30)  # shorter extra time is not overtime
    workdays: Mapped[str] = mapped_column(String(7), default="012345")    # 0=Monday .. 6=Sunday
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)      # for people with no shift/site shift


class Holiday(Base):
    __tablename__ = "holidays"
    id: Mapped[int] = mapped_column(primary_key=True)
    day: Mapped[date] = mapped_column(Date, unique=True)
    name: Mapped[str] = mapped_column(String(100))


LEAVE_KINDS = ("annual", "sick", "casual", "unpaid", "other")


class Leave(Base):
    __tablename__ = "leaves"
    id: Mapped[int] = mapped_column(primary_key=True)
    person_id: Mapped[int] = mapped_column(ForeignKey("people.id", ondelete="CASCADE"), index=True)
    start: Mapped[date] = mapped_column(Date)
    end: Mapped[date] = mapped_column(Date)
    kind: Mapped[str] = mapped_column(String(20), default="annual")
    note: Mapped[str | None] = mapped_column(String(200), nullable=True)
    # approved (added by HR) | pending (asked for on WhatsApp) | rejected. Only approved leave counts.
    status: Mapped[str] = mapped_column(String(10), default="approved")
    source: Mapped[str | None] = mapped_column(String(20), nullable=True)   # None = HR, "whatsapp"


class Person(Base):
    __tablename__ = "people"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), index=True)
    employee_code: Mapped[str | None] = mapped_column(String(50), nullable=True)
    site_id: Mapped[int | None] = mapped_column(ForeignKey("sites.id", ondelete="SET NULL"), nullable=True)
    shift_id: Mapped[int | None] = mapped_column(ForeignKey("shifts.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    # WhatsApp reminder times "HH:MM", "off", or None = the company default
    remind_in: Mapped[str | None] = mapped_column(String(5), nullable=True)
    remind_out: Mapped[str | None] = mapped_column(String(5), nullable=True)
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
    check_out: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    check_out_source: Mapped[str | None] = mapped_column(String(20), nullable=True)
    site_id: Mapped[int | None] = mapped_column(ForeignKey("sites.id", ondelete="SET NULL"), nullable=True)
    # {"in": {"lat", "lon", "distance_m"}, "out": {...}} when a location was sent
    location: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    liveness: Mapped[str | None] = mapped_column(String(20), nullable=True)  # passed | no_turn | not_checked
    # photo / video the check-in and check-out were made from (path under data/proofs)
    proof_in: Mapped[str | None] = mapped_column(String(120), nullable=True)
    proof_out: Mapped[str | None] = mapped_column(String(120), nullable=True)


class GroupPhoto(Base):
    """A photo posted in a watched WhatsApp group and what was found in it (shown on the
    WhatsApp group page; nothing is ever sent to the group)."""
    __tablename__ = "group_photos"
    id: Mapped[int] = mapped_column(primary_key=True)
    day: Mapped[date] = mapped_column(Date, index=True)
    taken_at: Mapped[datetime] = mapped_column(DateTime)
    group_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    proof: Mapped[str | None] = mapped_column(String(120), nullable=True)     # path under data/proofs
    faces: Mapped[int] = mapped_column(Integer, default=0)
    unknown: Mapped[int] = mapped_column(Integer, default=0)
    # [{"person_id", "name", "action", "check_in", "ppe"}]
    people: Mapped[list | None] = mapped_column(JSON, nullable=True)


class BotMessage(Base):
    """A message the WhatsApp bot sends first: a reminder, or HR's answer to a request. `key` makes each
    one unique (e.g. one check-in reminder per person per day); sent_at is set once delivered."""
    __tablename__ = "bot_messages"
    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(80), unique=True)
    person_id: Mapped[int] = mapped_column(ForeignKey("people.id", ondelete="CASCADE"), index=True)
    text: Mapped[str] = mapped_column(String(1000))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    result: Mapped[str | None] = mapped_column(String(20), nullable=True)   # sent | skipped


class ChatMessage(Base):
    """Every message in the bot's private chats, both ways (the Chats page). direction: in (from the person)
    or out (from the bot); kind: text | photo | video | location | image (a picture the bot sent)."""
    __tablename__ = "chat_messages"
    id: Mapped[int] = mapped_column(primary_key=True)
    phone: Mapped[str] = mapped_column(String(20), index=True)
    person_id: Mapped[int | None] = mapped_column(ForeignKey("people.id", ondelete="SET NULL"), nullable=True)
    direction: Mapped[str] = mapped_column(String(3))
    kind: Mapped[str] = mapped_column(String(10), default="text")
    text: Mapped[str] = mapped_column(String(4000), default="")
    media: Mapped[str | None] = mapped_column(String(120), nullable=True)   # photo/video file under data/chat_media
    at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, index=True)


class HelpRequest(Base):
    """From the WhatsApp chat, for HR: kind "login" (forgotten login, approved by the HR Manager
    first), "problem" (an attendance problem the bot could not solve) or "app_checkin" (the
    employee says they checked in on the attendance app; status "noted"). The employee is told
    on WhatsApp when HR decides."""
    __tablename__ = "help_requests"
    id: Mapped[int] = mapped_column(primary_key=True)
    person_id: Mapped[int] = mapped_column(ForeignKey("people.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(20), default="login")
    note: Mapped[str | None] = mapped_column(String(300), nullable=True)
    status: Mapped[str] = mapped_column(String(10), default="pending")   # pending | approved | rejected | noted
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class GuestRequest(Base):
    """A request from a WhatsApp number that is not a registered person (leave, login, problem...): kept by
    phone and the name saved on the bot phone. HR contacts them and marks it done."""
    __tablename__ = "guest_requests"
    id: Mapped[int] = mapped_column(primary_key=True)
    phone: Mapped[str] = mapped_column(String(20), index=True)
    name: Mapped[str] = mapped_column(String(100), default="")
    kind: Mapped[str] = mapped_column(String(20), default="problem")   # leave | login | problem | app_checkin | reminder
    note: Mapped[str | None] = mapped_column(String(300), nullable=True)
    status: Mapped[str] = mapped_column(String(10), default="pending")   # pending | approved | rejected | noted
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    reply: Mapped[str | None] = mapped_column(String(500), nullable=True)         # HR's decision, for the bot
    reply_sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class LoginFailure(Base):
    """One failed HR login. Kept in the database so the lockout holds across workers and hosts."""
    __tablename__ = "login_failures"
    __table_args__ = (Index("ix_login_failures_user_at", "username", "at"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(80))
    at: Mapped[datetime] = mapped_column(DateTime)  # UTC


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
