"""Optional colorful UI entry point. Existing main.py remains available unchanged."""
from ui.cli import main

if __name__ == '__main__':
    raise SystemExit(main())
