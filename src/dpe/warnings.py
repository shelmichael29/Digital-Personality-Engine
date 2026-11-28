import sys


def warn(source, reason):
    message = " ".join(f"{source}: {reason}".splitlines())
    print(f"warning: {message}", file=sys.stderr)
