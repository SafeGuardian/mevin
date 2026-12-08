import os

os.environ.setdefault("MEVIN_LSP", "0")  # language servers start in the LSP test only; elsewhere they would slow every patch
os.environ.setdefault("MEVIN_HOST_SHELL", "1")  # tests run commands on the host; the policy test turns it off
