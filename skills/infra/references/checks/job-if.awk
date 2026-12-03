# Print the job-level `if:` expression of the job block on stdin as one line.
# A plain scalar is printed as written; a folded or literal block scalar (`>-`, `|-`, ...)
# has its lines trimmed and joined by single spaces. Prints one line per `if:` key found.
function emit() { if (open) { print expr; open = 0 } }
# A valid header is `>` or `|` with at most one indentation digit (1-9) and one chomping
# sign, in either order. Anything else (`>123`, `>--`) is not YAML, so leave it as a
# plain value that no expected guard can equal.
/^    if:[[:space:]]*[>|]([1-9][-+]?|[-+][1-9]?)?[[:space:]]*$/ { emit(); open = 1; expr = ""; next }
/^    if:/ {
  emit(); line = $0
  sub(/^    if:[[:space:]]*/, "", line); sub(/[[:space:]]+$/, "", line)
  print line; next
}
open && /^      / {
  line = $0; sub(/^[[:space:]]+/, "", line); sub(/[[:space:]]+$/, "", line)
  expr = (expr == "" ? line : expr " " line); next
}
open && /^[[:space:]]*$/ { next }
{ emit() }
END { emit() }
