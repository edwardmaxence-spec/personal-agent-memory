"""Opt-in mechanisms supported by this worktree."""
AVAILABLE = ('contrast', 'boundary', 'twostage')


def add_mechanism_argument(parser):
    parser.add_argument("--mechanism", action="append", choices=AVAILABLE, default=[],
                        help="Enable a research mechanism. Repeat to combine. Default: baseline.")


def selected(names):
    active = frozenset(names)
    if active.difference(AVAILABLE):
        raise ValueError(f"Unknown mechanism for this version: {active.difference(AVAILABLE)}")
    return active
