from typing import NewType

from ..contracts import ActiveConfiguration

# A detached starting snapshot, NOT an authorized request or effective-target admission.
# The future LLM pipeline must apply model/endpoint/thinking overrides before credentials.
# Read provider.name/settings/extension directly; no redundant flattened config JSON bag.
RequestDefaults = NewType("RequestDefaults", ActiveConfiguration)
