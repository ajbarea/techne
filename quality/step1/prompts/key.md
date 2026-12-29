Someone needs the request below answered from the source below. They will read a digest of the source instead of the source itself. Write {count} questions that test whether a digest kept what the request needs.

Rules for each question:

- The request needs its answer. Skip trivia that a good digest should leave out.
- The source states the answer in one place, as a specific fact: a number, a name, a cause, a condition, a decision, an exception, or an explicit "not done".
- It stands alone. It names what it asks about and does not mention a line, a digest or another question.
- It does not give away its own answer or another question's answer.
- `answer` is short and complete.
- `quote` is copied character for character from one line of the source, long enough to show the answer. A script rejects the question if the quote is not in the source.
- `risk` is `security`, `destructive-operation` or `governance` when the fact is about that (a credential, permission or vulnerability; deleting or overwriting data; a rule on who may do or approve something). Otherwise it is `none`.

Spread the questions over the whole source, the middle and the end included.
{kept}
<request>
{request}
</request>

<source>
{source}
</source>

Return JSON matching the schema you were given.
