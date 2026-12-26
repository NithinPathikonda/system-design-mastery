# System Design: Search Autocomplete (Typeahead)
**Difficulty**: `SDE-III Bar Raiser`

## Prompt
> "As users type into a search box, return the top 5 query suggestions within 100 ms."

## Try it first (45 min)
1. Why is walking an entire Trie subtree on every keystroke too slow, and how do you make lookup `O(prefix length)`?
2. How do you update suggestion frequencies without blocking live reads?
3. How do you shard a Trie when prefix `'s'` has 10× more traffic than `'z'`?
4. How do you filter offensive or trending queries quickly?

Then compare with [design.md](./design.md).
