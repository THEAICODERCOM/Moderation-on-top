from sqlalchemy import Column, Integer, String, Text, DateTime, BigInteger, JSON
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import sessionmaker
import datetime
import config

Base = declarative_base()

class ServerMemory(Base):
    __tablename__ = 'server_memory'
    
    guild_id = Column(BigInteger, primary_key=True)
    rules_logic = Column(Text)  # Structured rule logic from AI
    faq_data = Column(JSON)      # Parsed FAQ data
    pinned_context = Column(Text) # Pinned messages context
    slang_jokes = Column(JSON)   # Server-specific slang/jokes
    updated_at = Column(DateTime, default=datetime.datetime.utcnow, onupdate=datetime.datetime.utcnow)

class ModerationLog(Base):
    __tablename__ = 'moderation_logs'
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(BigInteger, index=True)
    user_id = Column(BigInteger)
    action = Column(String(50))
    reason = Column(Text)
    excerpt = Column(Text)
    explanation = Column(Text)
    timestamp = Column(DateTime, default=datetime.datetime.utcnow)

# Database Engine Setup
engine = create_async_engine(config.DATABASE_URL.replace("sqlite://", "sqlite+aiosqlite://"), echo=False)
AsyncSessionLocal = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

async def init_db():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

async def get_session() -> AsyncSession:
    async with AsyncSessionLocal() as session:
        yield session
