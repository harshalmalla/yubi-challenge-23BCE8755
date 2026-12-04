import argparse


def main() -> None:
    parser = argparse.ArgumentParser(prog="portfolio")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--accounts", type=int, default=50)
    parser.add_argument("--days", type=int, default=504)
    args = parser.parse_args()
    print(f"seed={args.seed} accounts={args.accounts} days={args.days}")


if __name__ == "__main__":
    main()
