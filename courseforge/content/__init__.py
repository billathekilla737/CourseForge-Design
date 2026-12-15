"""CourseForge Design: content area."""
# "Build a whole course" registers its routes when the area is imported, and
# so does each of its feature modules (docs/BUILDOUT-EXTENSIONS.md): copying a
# build to the instructor's other sections, taking a send back out of Canvas,
# and fixing what the checks found.
from . import buildout_routes  # noqa: F401,E402
from . import buildout_copy, repair, unsend  # noqa: F401,E402
