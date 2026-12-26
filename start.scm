#!/usr/bin/env -S guix repl --
!#
;;; start.scm — get the latest BudgetBuddy, set up what it needs with Guix, and start it.
;;;
;;; Run it from a clone:   ./start.scm        (or: guix repl -- start.scm)
;;; Run it on its own:     guix repl -- start.scm
;;;   With no clone around it, it clones the repo to $BUDGETBUDDY_DIR
;;;   (default ~/src/budget_buddy) and starts from there.
;;; Arguments after the script name are passed on to the app.
;;;
;;; Steps: 1. git pull (fast-forward only; a failed pull, e.g. offline, is
;;; reported and the app starts anyway), 2. guix shell -m manifest.scm
;;; (python + python-pyside-6), 3. python3 -m budgetbuddy.

(use-modules (ice-9 format))

(define repo-url "https://github.com/mauriciosantoshoyos-hub/budget_buddy.git")

(define (say fmt . args)
  (apply format #t (string-append "start.scm: " fmt "~%") args))

(define (script-path)
  ;; guix repl puts the script first in the program arguments.
  (let ((args (command-line)))
    (and (pair? args) (file-exists? (car args)) (canonicalize-path (car args)))))

(define (clone-of? dir)
  (and dir
       (file-exists? (string-append dir "/.git"))
       (file-exists? (string-append dir "/budgetbuddy/__main__.py"))))

(define (default-dir)
  (or (getenv "BUDGETBUDDY_DIR")
      (string-append (or (getenv "HOME") ".") "/src/budget_buddy")))

(define (have-git?)
  (zero? (status:exit-val (system "command -v git >/dev/null 2>&1"))))

(define (git . args)
  "Run git with ARGS (through `guix shell git` when git isn't installed); #t on success."
  (let ((cmd (if (have-git?)
                 (cons "git" args)
                 (append '("guix" "shell" "git" "--" "git") args))))
    (zero? (status:exit-val (apply system* cmd)))))

(define (repo-dir)
  "Return the clone to start from, cloning it first when there is none."
  (let* ((here (let ((s (script-path))) (and s (dirname s))))
         (dir (if (clone-of? here) here (default-dir))))
    (cond
     ((clone-of? dir)
      (say "updating ~a" dir)
      (unless (git "-C" dir "pull" "--ff-only")
        (say "could not pull (offline, or local changes?) — starting the copy you have")))
     (else
      (say "cloning ~a into ~a" repo-url dir)
      (system* "mkdir" "-p" (dirname dir))
      (unless (git "clone" repo-url dir)
        (say "clone failed")
        (exit 1))))
    dir))

(define (main)
  (let* ((dir (repo-dir))
         (args (let ((all (command-line)))
                 (if (and (pair? all) (script-path)) (cdr all) '()))))
    (chdir dir)
    (say "starting BudgetBuddy from ~a" dir)
    ;; guix shell builds the environment from manifest.scm (first run downloads
    ;; PySide6), then replaces this process with the app.
    (apply execlp "guix" "guix" "shell" "-m" "manifest.scm" "--"
           "python3" "-m" "budgetbuddy" args)))

(main)
