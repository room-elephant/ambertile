"""Where the plugin under test lives. Importing this makes its scripts importable."""
import os
import sys

PLUGIN = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "plugins", "ambertile")
SCRIPTS = os.path.join(PLUGIN, "scripts")

sys.path.insert(0, SCRIPTS)
