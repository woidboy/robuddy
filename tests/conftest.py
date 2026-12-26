import importlib.util
import sys
from pathlib import Path

# Import the sources as the "robuddy" package without building the app first.
src = Path(__file__).parent.parent / "src"
spec = importlib.util.spec_from_file_location("robuddy", src / "__init__.py", submodule_search_locations=[str(src)])
module = importlib.util.module_from_spec(spec)
sys.modules["robuddy"] = module
spec.loader.exec_module(module)
