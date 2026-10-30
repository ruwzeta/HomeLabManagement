# Run against the full Lovelace storage envelope with --slurpfile style and food.
def view($path): .data.config.views[] | select(.path == $path);
def heading($name): any(.cards[]?; .type == "heading" and .heading == $name);
def placeholder: .cards == [{"type":"heading", "heading":"New section"}];

. as $storage
| if all(["home", "coffee", "gaming"][]; . as $path |
  ([$storage | view($path)] | length) == 1) then . else error("Expected one Home, Coffee and Gaming view") end
| (view("home").sections | map(select(heading("Gaming")))) as $gaming
| if ($gaming | length) == 1 and
     ([view("home").sections[] | select(heading("Quick actions"))] | length) == 1 and
     ([view("home").sections[] | select(heading("Explore"))] | length) == 0 and
     ([view("coffee").sections[] | select(heading("Food ideas"))] | length) == 0
  then . else error("Unexpected sections or refresh already installed") end
| (view("home")) |= (
    .header = ((.header // {}) * $style[0].home_header)
    | .sections |= map(select((heading("Gaming") or placeholder) | not))
  )
| (view("home").sections[] | select(heading("Quick actions")).cards) |=
    (.[0:1] + [$style[0].home_banner] + .[1:])
| (view("home").sections) |= (.[0:1] + [$style[0].home_links] + .[1:])
| (view("coffee")) |= (
    .header = ((.header // {}) * $style[0].coffee_header)
    | .max_columns = 2
    | .sections = ((.sections | map(select(placeholder | not))) + [$food[0]])
  )
| (view("gaming")) |= (
    .header = ((.header // {}) * $style[0].gaming_header)
    | .max_columns = 3
    | .sections = ([$style[0].gaming_hero] +
        ($gaming | map((.cards[] | select(.type == "heading" and .heading == "Gaming").heading) = "Steam & PlayStation")) +
        (.sections | map(select(placeholder | not))))
  )
