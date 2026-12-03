# Print the job-level `if:` expression of the job block on stdin as one line.
# A plain scalar is printed as written; a folded or literal block scalar (`>-`, `|-`, ...)
# has its lines trimmed and joined by single spaces. Prints one line per `if:` key found.
function emit() { if (open) { print expr; open = 0 } }
# A valid header is `>` or `|` with an optional chomping sign and, at most, the one
# indentation digit this layout allows: 2, since a job-level `if:` sits at four spaces and
# its body at six. Anything else (`>123`, `>--`, `>3`) is left as a plain value that no
# expected guard can equal, so it fails rather than being folded.
/^    if:[[:space:]]*[>|](2[-+]?|[-+]2?)?[[:space:]]*$/ { emit(); open = 1; expr = ""; next }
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
