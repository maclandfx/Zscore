"""
工作区管理器 - 保存/加载用户视图配置
"""
import json
import os
from pathlib import Path
from typing import Dict, Any, Optional
from datetime import datetime

WORKSPACE_FILE = Path.home() / ".sector_heat_workspaces.json"

DEFAULT_WORKSPACE = {
    "name": "默认工作区",
    "layout_version": "industrial",
    "density_mode": "standard",
    "theme": "light",
    "selected_sector": "银行",
    "active_main_tab": "资金流向",
    "active_flow_tab": "资金全景分析",
    "sidebar_expanded": {
        "数据概览": True,
        "数据源与参数": True,
        "选股模式": False,
        "板块导航": False,
    },
    "created_at": None,
}


def _load_all() -> Dict[str, Any]:
    """加载所有工作区"""
    if WORKSPACE_FILE.exists():
        try:
            with open(WORKSPACE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {"workspaces": {}, "last_used": None}


def _save_all(data: Dict[str, Any]):
    """保存所有工作区"""
    with open(WORKSPACE_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def list_workspaces() -> Dict[str, str]:
    """返回工作区名称列表 {id: name}"""
    data = _load_all()
    return {wid: ws.get("name", wid) for wid, ws in data.get("workspaces", {}).items()}


def save_workspace(name: str, state: Dict[str, Any]) -> str:
    """保存当前状态为工作区，返回工作区ID"""
    data = _load_all()
    wid = f"ws_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
    workspace = {
        "name": name,
        "layout_version": state.get("layout_version", "industrial"),
        "density_mode": state.get("density_mode", "standard"),
        "theme": state.get("theme", "light"),
        "selected_sector": state.get("selected_sector", "银行"),
        "active_main_tab": state.get("active_main_tab", "资金流向"),
        "active_flow_tab": state.get("active_flow_tab", "资金全景分析"),
        "sidebar_expanded": state.get("sidebar_expanded", DEFAULT_WORKSPACE["sidebar_expanded"]),
        "created_at": datetime.now().isoformat(),
    }
    data["workspaces"][wid] = workspace
    data["last_used"] = wid
    _save_all(data)
    return wid


def load_workspace(wid: str) -> Optional[Dict[str, Any]]:
    """加载指定工作区"""
    data = _load_all()
    ws = data.get("workspaces", {}).get(wid)
    if ws:
        data["last_used"] = wid
        _save_all(data)
    return ws


def delete_workspace(wid: str) -> bool:
    """删除工作区"""
    data = _load_all()
    if wid in data.get("workspaces", {}):
        del data["workspaces"][wid]
        if data.get("last_used") == wid:
            data["last_used"] = None
        _save_all(data)
        return True
    return False


def get_last_used() -> Optional[Dict[str, Any]]:
    """获取上次使用的工作区"""
    data = _load_all()
    last_id = data.get("last_used")
    if last_id:
        return data.get("workspaces", {}).get(last_id)
    return None


def apply_to_session_state(workspace: Dict[str, Any], session_state: Any):
    """将工作区配置应用到 session_state"""
    for key in ["layout_version", "density_mode", "theme", "selected_sector",
                "active_main_tab", "active_flow_tab", "sidebar_expanded"]:
        if key in workspace:
            session_state[key] = workspace[key]
