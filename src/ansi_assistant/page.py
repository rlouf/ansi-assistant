"""Use the same assets in the local service and portable offline demo."""

import json
from pathlib import Path

HERE = Path(__file__).parent / "web"


def page(hosted=True):
    def read(name):
        return (HERE / name).read_text(encoding="utf-8")

    return (
        read("index.html")
        .replace("/*STYLE*/", read("style.css"))
        .replace(
            "/*APP*/",
            read("scene.js")
            + "\nconst hosted = "
            + json.dumps(hosted)
            + ";\n"
            + read("client.js")
            + "\n"
            + read("app.js"),
        )
    ).encode()
