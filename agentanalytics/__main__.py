import sys

from agentanalytics import capture


def main(argv):
    if argv[:1] == ["capture"]:
        alias = argv[argv.index("--alias") + 1] if "--alias" in argv else "tab-next-and-slack-org-yvh6i7"
        capture.run(alias)
        return
    from agentanalytics import deploy
    deploy.main(argv)


if __name__ == "__main__":
    main(sys.argv[1:])
