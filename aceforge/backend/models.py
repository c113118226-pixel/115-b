from typing import Optional
from pydantic import BaseModel, Field


class RegisterRequest(BaseModel):
    username: str = Field(..., min_length=2, max_length=24)
    password: str = Field(..., min_length=4, max_length=64)


class LoginRequest(BaseModel):
    username: str
    password: str


class CreateRoomRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=32)
    small_blind: int = Field(50, ge=5, le=1000)
    big_blind: int = Field(100, ge=10, le=2000)
    buy_in: int = Field(5000, ge=200, le=100000)
    max_players: int = Field(6, ge=2, le=6)
    password: Optional[str] = Field(None, max_length=32)


class JoinRoomRequest(BaseModel):
    password: Optional[str] = None


class ActionRequest(BaseModel):
    action: str = Field(..., pattern="^(fold|check|call|raise|allin)$")
    amount: Optional[int] = Field(None, ge=0)


class VerifyRngRequest(BaseModel):
    seed: str
    commit_hash: str


class AdminChipAdjustRequest(BaseModel):
    player_id: str
    delta: int = Field(..., ge=-100000, le=100000)
    reason: Optional[str] = "管理員手動調整"
