"""Agent presentation and notification transitions."""

from typing import cast

from .common import KINDS, STATE_ORDER, STATES, Wire, age, number, seconds_since


def agent_state(agent: Wire) -> tuple[str, str]:
    """Return the state and its panel label."""
    if agent.get("alive") is False:
        return "ended", "TERMINATO"
    state = agent.get("state") or "unknown"
    return state, STATES.get(state, STATES["unknown"])


def ordered_agents(agents: list[Wire]) -> list[Wire]:
    """Sort waiting agents before working and idle agents."""

    def order(agent: Wire) -> tuple[bool, int, float]:
        seen = number(agent.get("seen"))
        return (
            agent.get("alive") is False,
            STATE_ORDER.get(cast(str, agent.get("state")), STATE_ORDER["unknown"]),
            -(seen or 0),
        )

    return sorted(agents, key=order)


def kind_name(kind: object) -> str:
    """The agent's own name: a kind the panel has no label for is shown as it is, never as a generic word."""
    kind = str(kind or "")
    if kind in KINDS and kind != "other":
        return KINDS[kind]
    name = kind if kind and kind != "other" else "Agente"
    return name[:1].upper() + name[1:]


def agent_title(agent: Wire) -> str:
    """Render an agent label with its PID."""
    name = kind_name(agent.get("kind"))
    return f"{name} · {agent['pid']}" if agent.get("pid") is not None else name


NOTIFY_TURN_S = 60


def transitions(
    previous: dict[str | None, tuple[str, float | None]], agents: list[Wire], now: float | None
) -> list[tuple[str, Wire]]:
    """Return notification transitions and update the previous agent states."""
    events, seen = [], set()
    for agent in agents:
        key = agent.get("key")
        state = agent_state(agent)[0]
        seen.add(key)
        before = previous.get(key)
        since = number(agent.get("state_t"))
        previous[key] = state, since if since is not None else now
        if before is None or before[0] == state:
            continue
        if state == "waiting":
            events.append(("waiting", agent))
        elif before[0] == "waiting":
            events.append(("resumed", agent))
        if (
            state == "idle"
            and before[0] == "working"
            and now is not None
            and before[1] is not None
            and now - before[1] >= NOTIFY_TURN_S
        ):
            events.append(("finished", agent))
    for key in set(previous) - seen:
        if previous.pop(key)[0] == "waiting":
            events.append(("resumed", {"key": key}))
    return events


def silence(agent: Wire, now: float) -> str:
    """Render a quiet working-agent warning."""
    seen = number(agent.get("seen"))
    if agent_state(agent)[0] == "working" and not agent.get("current") and seen is not None and now - seen > 300:
        return f"nessun segnale {age(seconds_since(now, seen))}"
    return ""
