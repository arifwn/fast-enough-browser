__version__ = "0.0.1"


def execute_from_command_line(argv=None):
    """Run the browser (the `feb` script and `python -m fastenough`)."""
    from fastenough.browser import main  # lazy: keep `import fastenough` light

    return main(argv)
