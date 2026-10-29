"""CLI: discover / ctl / app / sim."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from typing import Any

from bmahs.control import DeviceSession, strip_secret
from bmahs.discover import Discovery, discover_once
from bmahs.protocol import DEFAULT_AGENT_ID, QUERY_WAIT_SEC


def _print_json(obj: Any) -> None:
    json.dump(obj, sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")


async def cmd_discover(args: argparse.Namespace) -> int:
    devices = await discover_once(
        agent_id=args.agent,
        want=args.want,
        wait=args.timeout,
        enable_bonjour=not args.no_bonjour,
    )
    if not devices:
        print("未发现设备。确认与硬件在同一 IP 网段，且设备已按 BMAHS 发布。", file=sys.stderr)
        return 1
    rows = []
    for d in devices:
        rows.append(
            {
                "id": d.id,
                "name": d.display_name,
                "type": d.type,
                "svc": d.svc,
                "control": d.control,
                "state": d.state,
                "caps": d.caps,
            }
        )
        print(
            f"{d.id:24}  {d.type:10}  {d.svc:12}  {d.state:12}  {d.control}  {d.display_name}"
        )
    if args.json:
        _print_json(rows)
    return 0


async def _find_device(device_id: str, agent: str, want: str, wait: float):
    disc = Discovery(agent_id=agent, want=want)
    await disc.start()
    deadline = asyncio.get_running_loop().time() + wait
    try:
        while asyncio.get_running_loop().time() < deadline:
            device = disc.catalog.get(device_id)
            if device is not None:
                return device, disc
            await asyncio.sleep(0.1)
        known = ", ".join(d.id for d in disc.catalog.list()) or "(无)"
        raise SystemExit(f"未找到设备 {device_id}。当前可见: {known}")
    except BaseException:
        if disc.catalog.get(device_id) is None:
            await disc.close()
        raise


async def cmd_ctl(args: argparse.Namespace) -> int:
    extra: dict[str, Any] = {}
    for item in args.arg or []:
        if "=" not in item:
            raise SystemExit(f"--arg 需要 name=value，收到 {item}")
        key, value = item.split("=", 1)
        extra[key] = _coerce(value)
    device, disc = await _find_device(args.id, args.agent, args.want, args.timeout)
    session = DeviceSession(device, agent_id=args.agent)
    try:
        await session.connect()
        if args.action not in {"describe", "info", "who", "register", "hello"} and args.token:
            session._token = args.token  # noqa: SLF001 — CLI occupy token passthrough
        reply = await session.call(args.action, extra)
        public = strip_secret(reply) if args.action in {"describe", "info", "who", "hello"} else reply
        # occupy/release/control: user explicitly asked via CLI, print as protocol examples do.
        _print_json(public if args.action in {"describe", "info", "who"} else reply)
        if args.release and session.occupied:
            await session.release()
        return 0 if reply.get("ok", True) else 2
    finally:
        await session.close()
        await disc.close()


def _coerce(value: str) -> Any:
    lowered = value.lower()
    if lowered in {"true", "false"}:
        return lowered == "true"
    try:
        if "." in value:
            return float(value)
        return int(value)
    except ValueError:
        return value


async def cmd_sim(args: argparse.Namespace) -> int:
    kind = getattr(args, "type", "light") or "light"
    if kind == "display":
        from bmahs.sim_display import SimulatedDisplay

        device = SimulatedDisplay(name=args.name, device_id=args.id, port=args.port)
        label = "模拟屏"
    else:
        from bmahs.sim import SimulatedLight

        device = SimulatedLight(name=args.name, device_id=args.id, port=args.port)
        label = "模拟设备"
    await device.start()
    print(f"{label}已发布  id={device.id}  control={device.control}  name={device.name}", flush=True)
    print("按 Ctrl+C 停止", flush=True)
    try:
        while True:
            await asyncio.sleep(3600)
    except asyncio.CancelledError:
        raise
    finally:
        await device.close()
    return 0


def cmd_app(_args: argparse.Namespace) -> int:
    from bmahs.desktop.app import run

    return run()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bmahs",
        description="基于大模型的硬件控制智能体：发现局域网设备，并用大模型作为通用本地助手使用它们。",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_disc = sub.add_parser("discover", help="发送 query 并列出 announce")
    p_disc.add_argument("--want", default="*", help="品类过滤，默认 *")
    p_disc.add_argument("--agent", default=DEFAULT_AGENT_ID)
    p_disc.add_argument("--timeout", type=float, default=QUERY_WAIT_SEC)
    p_disc.add_argument("--no-bonjour", action="store_true")
    p_disc.add_argument("--json", action="store_true")

    p_ctl = sub.add_parser("ctl", help="连接 control 并发送一条 action")
    p_ctl.add_argument("action", help="如 describe / occupy / release / on")
    p_ctl.add_argument("--id", required=True, help="设备 id")
    p_ctl.add_argument("--agent", default=DEFAULT_AGENT_ID)
    p_ctl.add_argument("--token", default=None, help="occupy 返回的 token")
    p_ctl.add_argument("--arg", action="append", help="参数 name=value，可重复")
    p_ctl.add_argument("--want", default="*")
    p_ctl.add_argument("--timeout", type=float, default=QUERY_WAIT_SEC)
    p_ctl.add_argument("--release", action="store_true", help="命令结束后 release")

    p_app = sub.add_parser("app", help="启动本地桌面客户端")

    p_sim = sub.add_parser("sim", help="启动一台虚拟设备，供本机联调")
    p_sim.add_argument("--type", default="light", choices=["light", "display"],
                       help="light 或带屏 display")
    p_sim.add_argument("--name", default="客厅灯")
    p_sim.add_argument("--id", default=None)
    p_sim.add_argument("--port", type=int, default=9527)


    return parser


def main(argv: list[str] | None = None) -> None:
    from bmahs.logutil import setup_logging

    setup_logging()
    parser = build_parser()
    args = parser.parse_args(argv)
    # KI-063：--agent 保留原值上链（网关归一化存 holder、原始名存
    # holder_name 供展示）；只兜底空值，避免全员塌缩成 anonymous。
    if hasattr(args, "agent") and not str(args.agent or "").strip():
        args.agent = DEFAULT_AGENT_ID
    logging.getLogger("bmahs").info("cli %s", args.cmd)
    try:
        if args.cmd == "discover":
            raise SystemExit(asyncio.run(cmd_discover(args)))
        if args.cmd == "ctl":
            raise SystemExit(asyncio.run(cmd_ctl(args)))
        if args.cmd == "sim":
            try:
                raise SystemExit(asyncio.run(cmd_sim(args)))
            except KeyboardInterrupt:
                raise SystemExit(0)
        if args.cmd == "app":
            raise SystemExit(cmd_app(args))
    except KeyboardInterrupt:
        raise SystemExit(130)


if __name__ == "__main__":
    main()
