"""Choose only the missing side of the saved same-profile contrast comparison."""
import sys

ROUTES = {
    ("ubuntu24", "20261129.29.1", "7.0.0-1018-aws"): {
        "provider": "aws", "side": "after",
        "source": "2e1fa2fe97ca6b2bd0250dd7b7c885be787a5da5",
        "tree": "0ac6c7d0eff10105c72860d8dd304cf6ca073f38",
        "render": "197714c416f66ffb94a87105fc97139c13fbe528368059edeaecfcd733b11a85",
        "environment": "099360a9959ee25205f3b4de1a038e61209de930ab4f999ccbed60b8b9770544",
        "counterpart_run": "50392292946",
    },
    ("ubuntu24", "20261129.29.1", "7.0.0-1020-azure"): {
        "provider": "azure", "side": "before",
        "source": "43ec87c543b741ce3e47207d10df2ceb08b799d9",
        "tree": "f81eece7d58ef73ceed1887fb92e3e6ac156c276",
        "render": "30b3fbf67ae6dce740415bf9e3bc9b227a9216874f4950d0f1958311e6e98372",
        "environment": "850b6e2c343d030ec1a78492175476fa5481b2601e029de36e52cead5d3069bf",
        "counterpart_run": "50395331576",
    }
}

def main():
    selection = ROUTES.get(tuple(sys.argv[1:4]))
    if selection is None or len(sys.argv) != 6:
        raise SystemExit("Unqualified pairing runner; no browser or dependencies started")
    with open(sys.argv[4], "a", encoding="ascii") as outputs, open(sys.argv[5], "a", encoding="ascii") as env:
        for key, value in selection.items():
            print(f"{key}={value}", file=outputs)
            print(f"{key.upper()}={value}", file=env)
    print(f"Operations comparison: {selection['provider']} {selection['side']} only; saved counterpart run {selection['counterpart_run']}")

if __name__ == "__main__":
    main()
