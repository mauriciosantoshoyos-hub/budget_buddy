(use-modules (gnu packages python)
             (gnu packages xorg)
             (guix profiles))

(packages->manifest
 (list python
       (list python "tk")
       xorg-server-xvfb))
