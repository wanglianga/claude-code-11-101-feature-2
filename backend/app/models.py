"""SQLAlchemy 模型：全部为虚构模拟资料。"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Table,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base

opening_permit_links = Table(
    "opening_permit_links",
    Base.metadata,
    Column("opening_id", ForeignKey("opening_confirmations.id"), primary_key=True),
    Column("permit_id", ForeignKey("permits.id"), primary_key=True),
)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(256))
    display_name: Mapped[str] = mapped_column(String(64))
    # dispatcher 调度员 / field 现场员 / crew 班组长 / reviewer 复核员
    role: Mapped[str] = mapped_column(String(32), index=True)
    team_id: Mapped[int | None] = mapped_column(ForeignKey("teams.id"), nullable=True)

    team: Mapped["Team | None"] = relationship(back_populates="members_account")


class Team(Base):
    __tablename__ = "teams"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128), unique=True)
    leader_name: Mapped[str] = mapped_column(String(64))
    phone: Mapped[str] = mapped_column(String(32), default="")

    workers: Mapped[list["Worker"]] = relationship(
        back_populates="team", cascade="all, delete-orphan"
    )
    members_account: Mapped[list[User]] = relationship(back_populates="team")


class Worker(Base):
    """班组人员（用于进退场清点）。"""

    __tablename__ = "workers"

    id: Mapped[int] = mapped_column(primary_key=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), index=True)
    name: Mapped[str] = mapped_column(String(64))
    badge_no: Mapped[str] = mapped_column(String(32))
    role_title: Mapped[str] = mapped_column(String(64), default="养护工")

    team: Mapped[Team] = relationship(back_populates="workers")


class Road(Base):
    __tablename__ = "roads"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True)
    name: Mapped[str] = mapped_column(String(128))
    direction: Mapped[str] = mapped_column(String(64))
    length_m: Mapped[int] = mapped_column(Integer)
    lane_count: Mapped[int] = mapped_column(Integer, default=3)


class Entrance(Base):
    """沿线入口/匝道口（虚构）。落在实际控制范围内时必须告知并逐项确认。"""

    __tablename__ = "entrances"

    id: Mapped[int] = mapped_column(primary_key=True)
    road_id: Mapped[int] = mapped_column(ForeignKey("roads.id"), index=True)
    code: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(128))
    chainage_m: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(32), default="入口")


class Permit(Base):
    """占道作业申请 / 许可。"""

    __tablename__ = "permits"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    title: Mapped[str] = mapped_column(String(200))
    road_id: Mapped[int] = mapped_column(ForeignKey("roads.id"), index=True)
    lane_no: Mapped[int] = mapped_column(Integer)  # 1/2/3 车道
    work_start_m: Mapped[int] = mapped_column(Integer)
    work_end_m: Mapped[int] = mapped_column(Integer)
    work_start_at: Mapped[datetime] = mapped_column(DateTime)
    work_end_at: Mapped[datetime] = mapped_column(DateTime)

    strategy: Mapped[str] = mapped_column(String(16), default="precise")  # precise / unit100
    padding_m: Mapped[int] = mapped_column(Integer, default=150)

    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"))
    contact_name: Mapped[str] = mapped_column(String(64), default="")
    contact_phone: Mapped[str] = mapped_column(String(32), default="")

    # draft/submitted/approved/active/withdrawn/opened/rejected/revoked
    status: Mapped[str] = mapped_column(String(20), default="submitted", index=True)
    current_revision: Mapped[int] = mapped_column(Integer, default=0)

    submit_note: Mapped[str] = mapped_column(Text, default="")
    reject_reason: Mapped[str] = mapped_column(Text, default="")
    revoke_reason: Mapped[str] = mapped_column(Text, default="")

    approver_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    revisions: Mapped[list["ControlRevision"]] = relationship(
        back_populates="permit", cascade="all, delete-orphan", order_by="ControlRevision.revision_no"
    )
    items: Mapped[list["ControlItem"]] = relationship(
        back_populates="permit", cascade="all, delete-orphan"
    )
    session: Mapped["WorkSession | None"] = relationship(
        back_populates="permit", cascade="all, delete-orphan", uselist=False
    )


class ControlRevision(Base):
    """每次批准/重新核发产生一个控制修订；所有指令与回执都引用修订号。"""

    __tablename__ = "control_revisions"
    __table_args__ = (UniqueConstraint("permit_id", "revision_no", name="uq_rev_permit_no"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    permit_id: Mapped[int] = mapped_column(ForeignKey("permits.id"), index=True)
    revision_no: Mapped[int] = mapped_column(Integer)
    strategy: Mapped[str] = mapped_column(String(16))
    theoretical_start: Mapped[int] = mapped_column(Integer)
    theoretical_end: Mapped[int] = mapped_column(Integer)
    control_start: Mapped[int] = mapped_column(Integer)
    control_end: Mapped[int] = mapped_column(Integer)
    # current / superseded / cancelled / closed
    status: Mapped[str] = mapped_column(String(16), default="current", index=True)
    note: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    permit: Mapped[Permit] = relationship(back_populates="revisions")
    items: Mapped[list["ControlItem"]] = relationship(
        back_populates="revision",
        cascade="all, delete-orphan",
        order_by="ControlItem.id",
    )


class Device(Base):
    """虚构模拟控制设备 / 设施。"""

    __tablename__ = "devices"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(48), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(128))
    kind: Mapped[str] = mapped_column(String(32))  # warning/sign/isolation/gate/info
    road_id: Mapped[int] = mapped_column(ForeignKey("roads.id"), index=True)
    position_m: Mapped[int | None] = mapped_column(Integer, nullable=True)
    entrance_id: Mapped[int | None] = mapped_column(
        ForeignKey("entrances.id"), nullable=True
    )
    # precise 精确点/段 或 unit 按百米单元
    scope_type: Mapped[str] = mapped_column(String(16), default="precise")
    unit_code: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # idle / ordered / confirmed / rejected / removing / removed
    status: Mapped[str] = mapped_column(String(16), default="idle", index=True)

    # 模拟器行为：manual / auto_success / auto_reject
    sim_mode: Mapped[str] = mapped_column(String(16), default="auto_success")
    sim_delay_seconds: Mapped[float] = mapped_column(default=0.8)


class ControlItem(Base):
    """布控逐项确认条目：warning 警示 / isolation 隔离 / entrance_notice 入口告知。"""

    __tablename__ = "control_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    permit_id: Mapped[int] = mapped_column(ForeignKey("permits.id"), index=True)
    revision_id: Mapped[int] = mapped_column(ForeignKey("control_revisions.id"), index=True)
    category: Mapped[str] = mapped_column(String(20), index=True)
    name: Mapped[str] = mapped_column(String(200))
    detail: Mapped[str] = mapped_column(Text, default="")
    position_m: Mapped[int | None] = mapped_column(Integer, nullable=True)
    entrance_id: Mapped[int | None] = mapped_column(
        ForeignKey("entrances.id"), nullable=True
    )
    device_id: Mapped[int | None] = mapped_column(ForeignKey("devices.id"), nullable=True)
    zone_id: Mapped[int | None] = mapped_column(
        ForeignKey("control_zones.id", ondelete="SET NULL"), nullable=True
    )
    required: Mapped[bool] = mapped_column(Boolean, default=True)
    # pending / confirmed / failed
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    confirmed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    confirm_note: Mapped[str] = mapped_column(Text, default="")

    revision: Mapped[ControlRevision] = relationship(back_populates="items")
    permit: Mapped[Permit] = relationship(back_populates="items")


class ControlZone(Base):
    """物理控制区段（按所有生效修订端点原子切分），通过引用来表达共用防护。"""

    __tablename__ = "control_zones"
    __table_args__ = (UniqueConstraint("road_id", "start_m", "end_m", name="uq_zone_interval"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    road_id: Mapped[int] = mapped_column(ForeignKey("roads.id"), index=True)
    start_m: Mapped[int] = mapped_column(Integer)
    end_m: Mapped[int] = mapped_column(Integer)
    # active 有有效引用 / released 已无引用并解除
    status: Mapped[str] = mapped_column(String(16), default="active", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    released_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    refs: Mapped[list["ZoneRef"]] = relationship(
        back_populates="zone", cascade="all, delete-orphan"
    )


class ZoneRef(Base):
    """区段对某份控制修订（进而对某份申请）的引用。引用计数决定能否解除。"""

    __tablename__ = "zone_refs"
    __table_args__ = (UniqueConstraint("zone_id", "revision_id", name="uq_zone_ref"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    zone_id: Mapped[int] = mapped_column(
        ForeignKey("control_zones.id", ondelete="CASCADE"), index=True
    )
    permit_id: Mapped[int] = mapped_column(ForeignKey("permits.id"), index=True)
    revision_id: Mapped[int] = mapped_column(ForeignKey("control_revisions.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    released_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    zone: Mapped[ControlZone] = relationship(back_populates="refs")


class WorkSession(Base):
    """班组签到开工 / 撤场。"""

    __tablename__ = "work_sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    permit_id: Mapped[int] = mapped_column(ForeignKey("permits.id"), unique=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"))
    # on_site 施工中 / withdrawn 已登记撤场
    status: Mapped[str] = mapped_column(String(16), default="on_site", index=True)
    check_in_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    check_in_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    withdraw_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    withdraw_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)

    permit: Mapped[Permit] = relationship(back_populates="session")
    presences: Mapped[list["WorkerPresence"]] = relationship(
        back_populates="session", cascade="all, delete-orphan"
    )
    equipment: Mapped[list["EquipmentItem"]] = relationship(
        back_populates="session", cascade="all, delete-orphan"
    )


class WorkerPresence(Base):
    __tablename__ = "worker_presences"
    __table_args__ = (
        UniqueConstraint("session_id", "worker_id", name="uq_presence_worker"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("work_sessions.id"), index=True)
    worker_id: Mapped[int] = mapped_column(ForeignKey("workers.id"))
    # on_site / checked_out
    state: Mapped[str] = mapped_column(String(16), default="on_site", index=True)
    check_in_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    check_out_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    session: Mapped[WorkSession] = relationship(back_populates="presences")


class EquipmentItem(Base):
    """施工设备撤离登记（区别于保留到通车确认时才拆除的防护/控制设备）。"""

    __tablename__ = "equipment_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("work_sessions.id"), index=True)
    name: Mapped[str] = mapped_column(String(128))
    code: Mapped[str] = mapped_column(String(48), default="")
    # on_site / removed
    state: Mapped[str] = mapped_column(String(16), default="on_site")
    removed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    session: Mapped[WorkSession] = relationship(back_populates="equipment")


class Command(Base):
    """下发给模拟设备的布控/解除指令。"""

    __tablename__ = "commands"

    id: Mapped[int] = mapped_column(primary_key=True)
    command_no: Mapped[str] = mapped_column(String(48), unique=True, index=True)
    permit_id: Mapped[int] = mapped_column(ForeignKey("permits.id"), index=True)
    revision_no: Mapped[int] = mapped_column(Integer)
    item_id: Mapped[int | None] = mapped_column(ForeignKey("control_items.id"), nullable=True)
    device_id: Mapped[int | None] = mapped_column(ForeignKey("devices.id"), nullable=True)
    action: Mapped[str] = mapped_column(String(16))  # deploy / remove
    # pending / responded
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class Receipt(Base):
    """设备回执。receipt_no 唯一保证重传幂等；revision_no 用于识别过期/旧回执。"""

    __tablename__ = "receipts"

    id: Mapped[int] = mapped_column(primary_key=True)
    receipt_no: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    command_id: Mapped[int | None] = mapped_column(ForeignKey("commands.id"), nullable=True)
    permit_id: Mapped[int] = mapped_column(ForeignKey("permits.id"), index=True)
    revision_no: Mapped[int] = mapped_column(Integer)
    device_id: Mapped[int | None] = mapped_column(ForeignKey("devices.id"), nullable=True)
    item_id: Mapped[int | None] = mapped_column(ForeignKey("control_items.id"), nullable=True)
    action: Mapped[str] = mapped_column(String(16))  # deploy / remove
    result: Mapped[str] = mapped_column(String(16))  # confirmed / rejected
    source: Mapped[str] = mapped_column(String(16), default="simulator")  # simulator/manual/inject
    # applied 已生效 / duplicate 重复回执 / stale 过期修订回执
    disposition: Mapped[str] = mapped_column(String(16), default="applied", index=True)
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class OpeningConfirmation(Base):
    """复核员签发的恢复通车确认；共用防护的多份申请合并为一张联合确认。"""

    __tablename__ = "opening_confirmations"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(48), unique=True, index=True)
    reviewer_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    scope_start_m: Mapped[int] = mapped_column(Integer)
    scope_end_m: Mapped[int] = mapped_column(Integer)
    revision_snapshot: Mapped[str] = mapped_column(Text, default="")
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    permits: Mapped[list[Permit]] = relationship(secondary=opening_permit_links)


# ==================================================================
# 方向切换办理（题眼）：A/B 两个可隔离车道段 + 段间门 + 两端入口 + B 支路
#
# 这里的状态全部来自“实际关闭回执 / 车辆事件台账 / 现场标志回执”，
# 绝不只是把许可上的方向字段改一下。所有表均为虚构模拟。
# ==================================================================


class DsOrder(Base):
    """一次临时车道反向通行办理单（含整条 / 分段两种边界方案）。"""

    __tablename__ = "ds_orders"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(48), unique=True, index=True)
    title: Mapped[str] = mapped_column(String(200), default="")
    # 关联的占道许可编号（仅文本引用，方向切换有独立互锁，不改许可方向字段）
    permit_code: Mapped[str] = mapped_column(String(40), default="")

    # draft 未选择边界方案 / active 办理中 / completed 已恢复 /
    # canceled_hold 操作员取消但现场保持 / rolling_back 安全回切办理中 /
    # closed_manual 转人工复核后终结
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)
    # whole 整条切换 / segmented 分段切换
    strategy: Mapped[str | None] = mapped_column(String(16), nullable=True)

    original_direction: Mapped[str] = mapped_column(String(8), default="west")
    # 请求（计划）方向 east=A→门→B；west=B→门→A（场景初始原方向）
    requested_direction: Mapped[str] = mapped_column(String(8), default="east")

    # 乐观锁版本：两人同时下发相反方向命令时，只有一个能基于旧版本成功
    version: Mapped[int] = mapped_column(Integer, default=1)
    # 阶段栅栏号：清空被推翻 / 取消 / 回切时 +1，旧阶段回执一律 stale_phase
    phase: Mapped[int] = mapped_column(Integer, default=1)
    # 虚构模拟时钟（自场景开始经过的“分钟”），用于复现第 1 / 第 6 分钟算例
    clock_min: Mapped[int] = mapped_column(Integer, default=0)

    connection_rechecked: Mapped[bool] = mapped_column(Boolean, default=False)
    connection_recheck_at_min: Mapped[int | None] = mapped_column(Integer, nullable=True)

    branch_service_at_min: Mapped[int | None] = mapped_column(Integer, nullable=True)
    full_connected_at_min: Mapped[int | None] = mapped_column(Integer, nullable=True)
    completed_at_min: Mapped[int | None] = mapped_column(Integer, nullable=True)

    canceled_at_min: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cancel_reason: Mapped[str] = mapped_column(Text, default="")
    canceled_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)

    manual_closed_at_min: Mapped[int | None] = mapped_column(Integer, nullable=True)
    manual_note: Mapped[str] = mapped_column(Text, default="")
    manual_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)

    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    segments: Mapped[list["DsSegment"]] = relationship(
        back_populates="order", cascade="all, delete-orphan",
        order_by="DsSegment.position",
    )
    devices: Mapped[list["DsDevice"]] = relationship(
        back_populates="order", cascade="all, delete-orphan",
        order_by="DsDevice.id",
    )
    events: Mapped[list["DsVehicleEvent"]] = relationship(
        back_populates="order", cascade="all, delete-orphan",
        order_by="DsVehicleEvent.id",
    )
    commands: Mapped[list["DsCommand"]] = relationship(
        back_populates="order", cascade="all, delete-orphan",
        order_by="DsCommand.id",
    )
    logs: Mapped[list["DsLog"]] = relationship(
        back_populates="order", cascade="all, delete-orphan",
        order_by="DsLog.id",
    )


class DsSegment(Base):
    """A 或 B 可隔离车道段及其占用 / 清空 / 标志方向状态。"""

    __tablename__ = "ds_segments"
    __table_args__ = (UniqueConstraint("order_id", "code", name="uq_ds_segment_code"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("ds_orders.id"), index=True)
    code: Mapped[str] = mapped_column(String(4))  # A / B
    name: Mapped[str] = mapped_column(String(128), default="")
    position: Mapped[int] = mapped_column(Integer, default=0)  # 0=西(A) 1=东(B)
    chainage_start_m: Mapped[int] = mapped_column(Integer, default=0)
    chainage_end_m: Mapped[int] = mapped_column(Integer, default=0)

    # 现场标志已确认方向（只有当前阶段成功回执才能改）
    field_direction: Mapped[str] = mapped_column(String(8), default="west")

    # 事件链路：online / offline（断联 -> 该段保持 unknown，绝不超时归零）
    feed_state: Mapped[str] = mapped_column(String(8), default="online")
    # 是否被注入“计数不平”
    count_flag: Mapped[bool] = mapped_column(Boolean, default=False)

    # 占用推导结果（每次事件 / 异常 / 复核后重算并持久化，便于门禁与测试读取）
    # occupied 有车 / empty_detected 台账平衡为 0 / unknown 缺号·不平·断联
    occupancy_state: Mapped[str] = mapped_column(String(16), default="occupied")
    inside_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ledger_balance: Mapped[int] = mapped_column(Integer, default=0)
    entry_count: Mapped[int] = mapped_column(Integer, default=0)
    exit_count: Mapped[int] = mapped_column(Integer, default=0)
    seq_max: Mapped[int] = mapped_column(Integer, default=0)
    integrity: Mapped[str] = mapped_column(String(16), default="ok")  # ok/gap/imbalance/offline

    # 人工复核清点基准
    basis: Mapped[str] = mapped_column(String(16), default="ledger")  # ledger/manual
    manual_base_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    manual_base_event_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    manual_valid: Mapped[bool] = mapped_column(Boolean, default=False)
    manual_note: Mapped[str] = mapped_column(Text, default="")
    manual_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    manual_at_min: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # 清空确认：none / confirmed / overturned；带确认时所处阶段，旧阶段确认不能越锁
    clear_status: Mapped[str] = mapped_column(String(16), default="none")
    clear_phase: Mapped[int | None] = mapped_column(Integer, nullable=True)
    clear_confirmed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    clear_confirmed_at_min: Mapped[int | None] = mapped_column(Integer, nullable=True)
    clear_basis: Mapped[str] = mapped_column(Text, default="")
    overturn_reason: Mapped[str] = mapped_column(Text, default="")
    overturned_at_min: Mapped[int | None] = mapped_column(Integer, nullable=True)

    order: Mapped["DsOrder"] = relationship(back_populates="segments")


class DsDevice(Base):
    """两端入口 / 段间门 / B 支路门 / A·B 方向标志等虚构控制设备。"""

    __tablename__ = "ds_devices"
    __table_args__ = (UniqueConstraint("order_id", "code", name="uq_ds_device_code"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("ds_orders.id"), index=True)
    code: Mapped[str] = mapped_column(String(16))  # ENT_A/ENT_B/GATE_AB/BR_B/SIGN_A/SIGN_B
    name: Mapped[str] = mapped_column(String(128))
    # entrance 端入口 / gate 段间门 / branch B独立支路 / sign 方向标志
    kind: Mapped[str] = mapped_column(String(16))
    scope: Mapped[str] = mapped_column(String(8), default="")  # A / B / AB

    # barrier 类：open / closed / opening / closing / fault
    # sign 类：east / west / switching / fault
    state: Mapped[str] = mapped_column(String(16), default="open")
    # 最近一次“已确认”的实际状态（区别于已下发未回执的 state）
    confirmed_state: Mapped[str] = mapped_column(String(16), default="open")
    pending: Mapped[bool] = mapped_column(Boolean, default=False)

    # manual / auto_success / auto_reject（本地模拟器行为）
    sim_mode: Mapped[str] = mapped_column(String(16), default="auto_success")
    last_result: Mapped[str] = mapped_column(String(16), default="")
    last_note: Mapped[str] = mapped_column(Text, default="")

    order: Mapped["DsOrder"] = relationship(back_populates="devices")


class DsVehicleEvent(Base):
    """车辆进 / 出事件台账（追加写，历史实际通行不可回滚抹除）。"""

    __tablename__ = "ds_vehicle_events"
    __table_args__ = (
        # 同一运营阶段内，应用到当前互锁的事件序号必须唯一且连续；
        # stale_phase 事件不占用当前序号空间，故用部分唯一索引。
        Index(
            "uq_ds_applied_event_seq",
            "order_id", "segment_code", "seq",
            unique=True,
            postgresql_where=text("disposition = 'applied'"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("ds_orders.id"), index=True)
    segment_code: Mapped[str] = mapped_column(String(4), index=True)
    # 传感器 / 模拟器事件序号（段内单调，缺号即 gap）
    seq: Mapped[int | None] = mapped_column(Integer, nullable=True)
    phase: Mapped[int] = mapped_column(Integer, default=1)
    # entry 进入 / exit 驶离
    kind: Mapped[str] = mapped_column(String(8))
    at_min: Mapped[int] = mapped_column(Integer, default=0)
    vehicle_ref: Mapped[str] = mapped_column(String(32), default="")
    # 若为初始在场车辆，记录模拟器计划驶离的模拟分钟，advance 时自动产生 exit
    planned_exit_min: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # applied 计入当前阶段占用 / stale_phase 旧阶段事件，只留痕不越锁
    disposition: Mapped[str] = mapped_column(String(16), default="applied", index=True)
    source: Mapped[str] = mapped_column(String(24), default="simulator")
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    order: Mapped["DsOrder"] = relationship(back_populates="events")


class DsCommand(Base):
    """方向切换互锁流程中下发给虚构设备的指令，带阶段栅栏号。"""

    __tablename__ = "ds_commands"

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("ds_orders.id"), index=True)
    command_no: Mapped[str] = mapped_column(String(48), unique=True, index=True)
    phase: Mapped[int] = mapped_column(Integer, default=1, index=True)
    device_code: Mapped[str] = mapped_column(String(16), default="")
    segment_code: Mapped[str | None] = mapped_column(String(4), nullable=True)
    # close / open / switch_sign / manual_confirm ...
    action: Mapped[str] = mapped_column(String(24))
    payload: Mapped[str] = mapped_column(Text, default="")  # 例如目标方向
    # pending / responded
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    result: Mapped[str] = mapped_column(String(16), default="")  # confirmed / rejected
    # 标志切换最早可确认的模拟分钟（下发分钟 + 1）
    ready_at_min: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    responded_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    order: Mapped["DsOrder"] = relationship(back_populates="commands")
    receipts: Mapped[list["DsReceipt"]] = relationship(
        back_populates="command", cascade="all, delete-orphan"
    )


class DsReceipt(Base):
    """设备回执。receipt_no 幂等；phase 过期 -> stale_phase，绝不越过当前互锁。"""

    __tablename__ = "ds_receipts"

    id: Mapped[int] = mapped_column(primary_key=True)
    receipt_no: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("ds_orders.id"), index=True)
    command_id: Mapped[int | None] = mapped_column(ForeignKey("ds_commands.id"), nullable=True)
    phase: Mapped[int] = mapped_column(Integer, default=1)
    device_code: Mapped[str] = mapped_column(String(16), default="")
    segment_code: Mapped[str | None] = mapped_column(String(4), nullable=True)
    action: Mapped[str] = mapped_column(String(24), default="")
    result: Mapped[str] = mapped_column(String(16), default="confirmed")
    # applied 已应用 / duplicate 重复 / stale_phase 旧阶段隔离
    disposition: Mapped[str] = mapped_column(String(16), default="applied", index=True)
    source: Mapped[str] = mapped_column(String(24), default="simulator")
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    command: Mapped["DsCommand | None"] = relationship(back_populates="receipts")


class DsLog(Base):
    """追加写的办理 / 互锁 / 异常日志，让现场状态始终可解释。"""

    __tablename__ = "ds_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("ds_orders.id"), index=True)
    at_min: Mapped[int] = mapped_column(Integer, default=0)
    level: Mapped[str] = mapped_column(String(8), default="info")  # info/success/warn/danger
    event: Mapped[str] = mapped_column(String(48), default="")
    message: Mapped[str] = mapped_column(Text, default="")
    actor_name: Mapped[str] = mapped_column(String(64), default="系统")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    order: Mapped["DsOrder"] = relationship(back_populates="logs")
