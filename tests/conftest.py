import os

# Prevent app.main from building the module-level production app at import
# time; contract tests construct apps via create_app(config) instead.
os.environ["FC_OWUI_BRIDGE_DEFER_APP"] = "1"
