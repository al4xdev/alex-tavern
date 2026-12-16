"""Plugin-owned namespace: `backend_logic.extensions.<namespace>` packages are plugin adds.

Core ships only this package so plugins have a parent to add their shared code under
(plugins2.md section 3). Core never imports anything below it; another plugin imports a
plugin's extension package only when it requires that plugin.
"""
