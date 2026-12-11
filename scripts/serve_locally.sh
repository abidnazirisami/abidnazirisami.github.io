#!/usr/bin/env bash
# Build the site and serve it at http://localhost:4000.
#
#   scripts/serve_locally.sh                # build once and serve
#   scripts/serve_locally.sh --watch        # rebuild when a file changes
#
# Any option is passed on to `jekyll serve`.
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."

os="$(uname -s)"

# macOS ships Ruby 2.6, which is too old for the github-pages gem. Put a
# Homebrew Ruby first on PATH if there is one. Homebrew does not do this
# itself. 3.3 comes first because GitHub Pages builds with it.
if [[ "$os" == Darwin ]] && command -v brew >/dev/null 2>&1; then
  for formula in ruby@3.3 ruby; do
    ruby_bin="$(brew --prefix "$formula" 2>/dev/null)/bin"
    if [[ -x "$ruby_bin/ruby" ]]; then
      export PATH="$ruby_bin:$PATH"
      break
    fi
  done
fi

install_hint() {
  case "$os" in
    Darwin)
      if ! command -v brew >/dev/null 2>&1; then
        echo "Install Homebrew (https://brew.sh), then run: brew install ruby@3.3"
      else
        echo "Run: brew install ruby@3.3"
      fi
      ;;
    Linux)
      echo "Install Ruby 3 with your package manager, for example: sudo apt install ruby-full build-essential zlib1g-dev"
      ;;
    *)
      echo "Install Ruby 3 or later: https://www.ruby-lang.org/en/documentation/installation/"
      ;;
  esac
}

if ! command -v ruby >/dev/null 2>&1; then
  echo "Ruby is not installed or not on PATH." >&2
  install_hint >&2
  exit 1
fi

if ! ruby -e 'exit(RUBY_VERSION.to_i >= 3)'; then
  echo "Ruby $(ruby -e 'print RUBY_VERSION') is too old. This site needs Ruby 3 or later." >&2
  install_hint >&2
  exit 1
fi

# Run the Bundler that belongs to the Ruby on PATH. The `bundle` launcher on
# PATH can belong to a Ruby that is no longer installed, and then it does not
# start.
if ! bundler_exe="$(ruby -e 'print Gem.bin_path("bundler", "bundle")' 2>/dev/null)"; then
  echo "Bundler is not installed for $(ruby -v). Run: gem install bundler" >&2
  exit 1
fi
bundle() { ruby "$bundler_exe" "$@"; }

# Use that Bundler as it is. Otherwise Bundler downloads the version recorded
# in Gemfile.lock and restarts itself through the launcher on PATH.
export BUNDLE_VERSION=system

# Install the gems on the first run, and again after Ruby or the Gemfile changes.
if ! bundle check >/dev/null 2>&1; then
  echo "Installing gems for Ruby $(ruby -e 'print RUBY_VERSION') ..."
  bundle install
fi

exec ruby "$bundler_exe" exec jekyll serve --no-watch "$@"
