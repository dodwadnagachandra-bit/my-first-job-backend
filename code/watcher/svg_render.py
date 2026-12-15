# Small program used by fetch_logos.py: turns ONE SVG picture into a PNG with the resvg_py library (Rust, no other
# programs needed). It runs as a separate program with a time limit, so a broken or very slow SVG cannot freeze or
# crash fetch_logos.py. fetch_logos.py has already refused SVGs with scripts or links to other files before this runs.
# Usage: python -I svg_render.py <folder with extra libraries> <longest side in px>   (SVG text on stdin, UTF-8)
# Writes the PNG to stdout. Exit codes: 0 = done, 2 = the SVG could not be drawn (reason on stderr),
# 3 = resvg_py is not installed (NO_RENDERER in fetch_logos.py).
import sys


def png_height(png):
    return int.from_bytes(png[20:24], "big") if len(png) >= 24 else 0


def main():
    sys.path.append(sys.argv[1])
    side = int(sys.argv[2])
    try:
        import resvg_py
    except ImportError:
        sys.exit(3)
    svg = sys.stdin.buffer.read().decode("utf-8")
    try:
        # width= keeps the picture's aspect ratio; when it is taller than wide, draw it again by its height instead.
        png = bytes(resvg_py.svg_to_bytes(svg_string=svg, width=side))
        if png_height(png) > side:
            png = bytes(resvg_py.svg_to_bytes(svg_string=svg, height=side))
    except Exception as error:  # resvg_py raises ValueError for a broken SVG
        sys.stderr.write(f"{type(error).__name__}: {error}"[:300])
        sys.exit(2)
    sys.stdout.buffer.write(png)


if __name__ == "__main__":
    main()
