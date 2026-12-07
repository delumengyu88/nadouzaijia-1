#!/bin/sh
# OnFailure is only valid in [Unit]. %n already includes the .service suffix,
# so nadou-alert@%n.service becomes nadou-alert@name.service.service.
set -eu
cd "$(dirname "$0")/.."

status=0
files=$(find ops -type f -name '*.service' | sort)
if [ -z "$files" ]; then
  echo "no service units under ops/" >&2
  exit 1
fi

for file in $files; do
  section=
  line_no=0
  while IFS= read -r line || [ -n "$line" ]; do
    line_no=$((line_no + 1))
    trimmed=$(printf '%s\n' "$line" | sed 's/^[[:space:]]*//; s/[[:space:]]*$//')
    case "$trimmed" in
      \[*\])
        section=$trimmed
        ;;
      OnFailure=*)
        if [ "$section" != "[Unit]" ]; then
          echo "$file:$line_no: OnFailure must be in [Unit] (found ${section:-no section})" >&2
          status=1
        fi
        value=${trimmed#OnFailure=}
        value=$(printf '%s\n' "$value" | sed 's/^[[:space:]]*//; s/[[:space:]]*$//')
        case "$value" in
          *%n.service*)
            echo "$file:$line_no: OnFailure=$value uses %n.service; %n already includes .service" >&2
            status=1
            ;;
        esac
        ;;
    esac
  done < "$file"
done

if ! command -v systemd-analyze >/dev/null 2>&1; then
  echo "systemd-analyze is required to verify ops/**/*.service" >&2
  exit 1
fi

# shellcheck disable=SC2086
set -- $files
verify=$(systemd-analyze verify "$@" 2>&1) || status=1
if [ -n "$verify" ]; then
  printf '%s\n' "$verify" >&2
  status=1
fi

exit "$status"
