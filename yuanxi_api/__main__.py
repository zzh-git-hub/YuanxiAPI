import argparse

from yuanxi_api import APP_NAME


def main() -> None:
    parser = argparse.ArgumentParser(prog="yuanxi_api", description=f"{APP_NAME} · 局域网模型服务")
    parser.parse_args()
    from yuanxi_api.gui import run

    run()


if __name__ == "__main__":
    main()
