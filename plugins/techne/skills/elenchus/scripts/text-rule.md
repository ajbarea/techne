
## What the catalog's text may hold

A program reads every line after you finish, and refuses each class entry that breaks one of these rules, with everything in it. Follow them exactly.

- **Words.** Every word must stand in `{words}`, which holds one lowercase word a line. It is not a dictionary: it has only the words and file names of techne's own files, so plain English words can be missing from it. The rule takes no account of upper and lower case, or of a `.` or `:` at a word's end; a word ends at a space, a quote, a backtick, a comma, a bracket or one of `;|=*!?<>`. A word with hyphens passes when each of its parts is in the list.
- **Looking words up.** Each finding in the plan has a `not_allowed` list: the words and paths of its own line that you may not use. For the words you choose yourself, search the list with Grep, many at a time, as in `^(lost|late|deploy)$` with the matching lines shown. A word that does not come back is not allowed: take another word and look that up.
- **Characters.** Plain ASCII only: `-` for a dash, `'` and `"` for quotes, no arrows, no ellipsis character, no tabs.
- **Paths.** Nothing with a `/` or `\` in it, unless the catalog already has that same path. Name a file of techne without its folders, and say what any other file is.
- **Numbers.** Numbers of up to six digits, percentages, dates, `rN` and `#N` are fine. `name#N` is for these repos only: {public}.
- **Size.** The file must stay within its `<!-- budget: N words -->`, and it is nearly full: `words` in the plan says how many words are free. You cannot run a counter, so pay for what you add where you add it. An entry must end no longer than it was: for each incident you add, take out the oldest one of that class, or shorten the entry by as many words. Write an incident in 20 words or fewer. An entry that grew is kept only while free words last.
