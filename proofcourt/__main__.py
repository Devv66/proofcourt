"""Run the bundled demo case from the terminal: python -m proofcourt"""

from .server import run_verification


def main() -> None:
    outcome = run_verification({})
    for result in outcome["results"]:
        verdict = result["verdict"]
        print(f"[{verdict['status']}] {result['claim']['text']}")
        print(f"    {verdict['reason']}")
        for item in result["evidence"]:
            print(f"    evidence {item['id']}: {item['summary']}")
    print(f"Ledger chain valid: {outcome['ledger_chain_valid']}")


if __name__ == "__main__":
    main()
