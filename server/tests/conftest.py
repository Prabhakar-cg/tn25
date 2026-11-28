import os

from hypothesis import settings

settings.register_profile("ci", max_examples=200)
settings.register_profile("nightly", max_examples=5000)
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "ci"))
