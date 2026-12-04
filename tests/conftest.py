from hypothesis import settings

# derandomize: the same examples every run, so a red build is reproducible.
# no deadline: a slow CI machine is not a bug.
settings.register_profile("ci", deadline=None, derandomize=True)
settings.load_profile("ci")
