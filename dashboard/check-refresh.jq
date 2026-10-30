# Validate transformed storage against --slurpfile before (the original storage).
def view($doc; $path): $doc.data.config.views[] | select(.path == $path);
def heading($name): any(.cards[]?; .type == "heading" and .heading == $name);
. as $new | $before[0] as $old
| [view($old; "home").sections[] | select(heading("Gaming"))][0] as $moved
| [view($new; "gaming").sections[] | select(heading("Steam & PlayStation"))] as $destination
| [view($old; "gaming").sections[].cards[] | select(.type != "heading")] as $old_gaming
| [$old.data.config.views[].sections[]?.cards[]? | select(.type != "heading")] as $old_cards
| [$new.data.config.views[].sections[]?.cards[]? | select(.type != "heading")] as $new_cards
| (($new | del(.data.config.views)) == ($old | del(.data.config.views))) and
  (($destination | length) == 1) and
  ($destination[0].cards[1:] == $moved.cards[1:]) and
  (([view($new; "home").sections[] | select(heading("Gaming"))] | length) == 0) and
  (view($new; "home").badges == view($old; "home").badges) and
  (all($old_cards[]; . as $card | any($new_cards[]; . == $card))) and
  (all($old_gaming[]; . as $card | any(view($new; "gaming").sections[].cards[]; . == $card))) and
  (([view($new; "coffee").sections[] | select(heading("Food ideas"))] | length) == 1) and
  (($new.data.config.views | map(select(.path != "home" and .path != "coffee" and .path != "gaming"))) ==
   ($old.data.config.views | map(select(.path != "home" and .path != "coffee" and .path != "gaming"))))
