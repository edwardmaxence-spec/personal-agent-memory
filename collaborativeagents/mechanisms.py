"""Opt-in mechanisms supported by this worktree."""
AVAILABLE = ('contrast', 'boundary', 'twostage')


def add_mechanism_argument(parser):
    parser.add_argument("--mechanism", action="append", choices=AVAILABLE, default=[],
                        help="Enable a research mechanism. Repeat to combine. Default: baseline.")


def add_evidence_argument(parser):
    parser.add_argument("--evidence-source", choices=("public", "oracle"), default="public",
                        help="Feedback evidence for contrast/boundary. public: visible conversation only "
                             "(main). oracle: simulator-private flags (upper-bound analysis).")


def selected(names):
    active = frozenset(names)
    if active.difference(AVAILABLE):
        raise ValueError(f"Unknown mechanism for this version: {active.difference(AVAILABLE)}")
    return active
