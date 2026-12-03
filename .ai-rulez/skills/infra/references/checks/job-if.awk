# Print the job-level `if:` expression of the job block on stdin as one line.
# A plain scalar is printed as written; a folded or literal block scalar (`>-`, `|-`, ...)
# has its lines trimmed and joined by single spaces. Prints one line per `if:` key found.
function emit() { if (open) { print expr; open = 0 } }
/^    if:[[:space:]]*[>|][-+0-9]*[[:space:]]*$/ { emit(); open = 1; expr = ""; next }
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
