;; Guix environment for BudgetBuddy: guix shell -m manifest.scm -- python3 -m budgetbuddy
;; python-pyside-6 brings Qt 6 (qtbase with the X11 "xcb" plugin, qtsvg for icons).
;; xvfb-run is only for running the window tests on a real X server without a display.
(specifications->manifest
 (list "python"
       "python-pyside-6"
       "xvfb-run"))
