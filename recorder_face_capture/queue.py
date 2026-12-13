"""Review queue for captures that could not be matched to a person."""

from __future__ import annotations

import json
import os
import secrets
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

import numpy as np

from .config import Config
from .vision import save_jpeg


@dataclass
class CaptureRecord:
    id: str
    time: str
    cluster: int
    image: str
    face_box: list[int] = field(default_factory=list)
    status: str = "pending"  # pending | named
    name: str = ""
    source: str = "capture"

    @property
    def pending(self) -> bool:
        return self.status == "pending"


class CaptureQueue:
    """A small JSON index plus JPEG files in the vault's ``待确认`` folder."""

    def __init__(self, config: Config) -> None:
        self.config = config
        self.directory = config.staging_posix
        self.directory.mkdir(parents=True, exist_ok=True)
        self.index_path = self.directory / "index.json"
        self.markdown_path = self.directory / "待确认.md"
        self.records: list[CaptureRecord] = []
        self._load()

    # -- persistence -------------------------------------------------------
    def _load(self) -> None:
        if not self.index_path.is_file():
            return
        try:
            payload = json.loads(self.index_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        entries = payload.get("entries", []) if isinstance(payload, dict) else []
        records: list[CaptureRecord] = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            try:
                records.append(
                    CaptureRecord(
                        id=str(entry["id"]),
                        time=str(entry.get("time", "")),
                        cluster=int(entry.get("cluster", 1)),
                        image=str(entry["image"]),
                        face_box=[int(value) for value in entry.get("face_box", [])],
                        status=str(entry.get("status", "pending")),
                        name=str(entry.get("name", "")),
                        source=str(entry.get("source", "capture")),
                    )
                )
            except (KeyError, TypeError, ValueError):
                continue
        self.records = records

    def _save(self) -> None:
        payload = {
            "version": 1,
            "entries": [asdict(record) for record in self.records],
        }
        temporary = self.index_path.with_suffix(".json.tmp")
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        os.replace(temporary, self.index_path)

    # -- queries -----------------------------------------------------------
    @property
    def pending(self) -> list[CaptureRecord]:
        return [record for record in self.records if record.pending]

    def find(self, capture_id: str) -> CaptureRecord | None:
        for record in self.records:
            if record.id == capture_id:
                return record
        return None

    def locate(self, record: CaptureRecord) -> Path:
        return self.directory / record.image

    def recent_cluster(self, cluster: int, seconds: float) -> bool:
        newest = None
        for record in self.records:
            if record.cluster != cluster:
                continue
            try:
                stamp = datetime.fromisoformat(record.time)
            except ValueError:
                continue
            if newest is None or stamp > newest:
                newest = stamp
        if newest is None:
            return False
        age = (datetime.now(newest.tzinfo) - newest).total_seconds()
        return age < seconds

    # -- writes ------------------------------------------------------------
    def add(
        self,
        image: np.ndarray,
        cluster: int,
        face_box: list[int],
        source: str = "capture",
    ) -> CaptureRecord:
        now = datetime.now().astimezone()
        stamp = now.strftime("%Y%m%d-%H%M%S")
        suffix = secrets.token_hex(2)
        capture_id = "%s-c%d-%s" % (stamp, cluster, suffix)
        filename = "%s_c%d_%s.jpg" % (stamp, cluster, suffix)
        save_jpeg(self.directory / filename, image)
        record = CaptureRecord(
            id=capture_id,
            time=now.isoformat(timespec="seconds"),
            cluster=cluster,
            image=filename,
            face_box=list(face_box),
            source=source,
        )
        self.records.append(record)
        self._save()
        self.write_markdown()
        return record

    def mark_named(self, capture_id: str, name: str, whole_cluster: bool = True) -> int:
        target = self.find(capture_id)
        if target is None:
            return 0
        changed = 0
        for record in self.records:
            if record.id == target.id or (whole_cluster and record.cluster == target.cluster):
                if record.pending:
                    record.status = "named"
                    record.name = name
                    changed += 1
        if changed:
            self._save()
            self.write_markdown()
        return changed

    def write_markdown(self) -> None:
        lines = [
            "# 记录仪自动抓拍待确认",
            "",
            "> 由佐夫 L9（PC Camera 模式）自动抓拍，尚未匹配到人物档案。",
            "> 命名后可归档到对应人物；也可以直接对 DSH 机器人说“这是某某”。",
            "",
            "| 时间 | 抓拍图 | 聚类 | 操作 |",
            "| --- | --- | --- | --- |",
        ]
        for record in self.records:
            if not record.pending:
                continue
            lines.append(
                '| %s | ![[%s\\|200]] | %d | `name %s "姓名"` |'
                % (record.time.replace("T", " ")[:19], record.image, record.cluster, record.id)
            )
        if not self.pending:
            lines.append("| — | 暂无待确认抓拍 | — | — |")
        lines += [
            "",
            "命名命令（在 DSH 工作区执行）：",
            "",
            "```",
            "python -m recorder_face_capture name <抓拍ID> \"姓名\" --relation 朋友",
            "```",
            "",
        ]
        temporary = self.markdown_path.with_suffix(".md.tmp")
        temporary.write_text("\n".join(lines), encoding="utf-8")
        os.replace(temporary, self.markdown_path)
