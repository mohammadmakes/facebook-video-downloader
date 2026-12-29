"""Entry point of the installed app. python runs isolated (-I), so add our folders ourselves."""
import os
import sys
import traceback

here = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [here, os.path.join(here, "lib")]
try:
    import app
    from waitress import serve
    app.log.info("started, engine %s", app.yt_dlp.version.__version__)
    serve(app.app, host="127.0.0.1", port=app.PORT, threads=12)
except BaseException:
    with open(os.path.join(os.environ["DATA_DIR"], "crash.txt"), "w", encoding="utf-8") as f:
        traceback.print_exc(file=f)
    raise
