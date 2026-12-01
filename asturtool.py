"""asturtool developer tool. Run it in any repository: python <path>/asturtool.py"""

import sys

if sys.version_info < (3, 11):
    sys.exit("asturtool: Python 3.11 or later is required.")

sys.dont_write_bytecode = True

from astur_tool.app import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
