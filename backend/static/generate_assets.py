
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from generate_assets import main


if __name__ == "__main__":
    main()
