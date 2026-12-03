"""Real-time WebSocket and CRDT collaboration package."""

from app.realtime.room_manager import RoomManager, extract_preview_text

__all__ = ["RoomManager", "extract_preview_text"]
