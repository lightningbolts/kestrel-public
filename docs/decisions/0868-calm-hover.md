# 0868 Hover on the landing figures eases, holds and has two reaches

- Date: 2026-12-22
- Task: K-971
- Changes: decision 0857 (the two pages' scripted figures); design spec section 10 (motion)

## Context

The owner, on the home page's connections figure: moving over the circles "looks like sudden flickering going over the mouse", and asked for the same check on the other new pages. Frame recordings in Chrome showed the cause. Hover changed in one frame, so crossing the gap between two circles went dim, bright, dim. The graph turned with the pointer, so a node could slide from under it. A node was picked up and let go at the same 18 px, so the edge flipped. The tip appeared and vanished at once, and for the near nodes only repeated the name and line already drawn beside them.

## Decision

On `/` and `/for-organizations`, a figure that reacts to the pointer follows these rules, from `components/landing/motion.ts`:

1. Each emphasis (a node's dimming, a line's dimming, colour and width, the ring, the tip's opacity) is a value that moves towards its target by at most `dt / 140 ms` a frame, so the speed is the same at 60 and 120 Hz. Going from node A to node B cross-fades from A's picture to B's, and a node dim for both stays dim.
2. A held node is let go only after 120 ms with nothing near it, so crossing a gap keeps it. Leaving the figure lets go at once, and the easing makes that smooth.
3. A node is picked up within 18 px, let go beyond 28 px, and another node takes over only when it is at least 6 px nearer.
4. Nothing turns while a node is held: the sway stops where it is, and so the names keep their sides. It eases back to the pointer after the let-go.
5. The tip shows only for a node whose text is not drawn on the canvas, fades in and out, follows its node, sits beside it and never over it, and stays inside the figure.
6. Reduced motion draws no movement and changes at once, and rules 2 and 3 still apply. The drawing loop asks for another frame only while something moves or a let-go waits, and no state is kept in React per frame.
7. A finger lifting is not the mouse leaving. A touch holds its node until the next touch, so the second touch opens it.
8. The map follows rules 1 and 4 for the state under the pointer, with these rules of its own:
   - The highlighted state is the one a click would open: the state under the pointer, taken at once, with no retention area for the one before. Only empty map is waited out (rule 2), and then the highlight ends, also under reduced motion, which asks for the frame that ends the wait.
   - The map does not turn while a state is held, and the pointer's hit test is repeated after every drawn frame, so the map never moves under a resting pointer without a new look at what is under it. A lifted state is hit where it stands as well as where it is raised.
   - The connections figure looks again after its own last step in the same way.
9. A menu that closes while it fades in leaves its copy at the opacity and offset it had, not at full brightness. A quiet link's underline and a link's thickness arrive over 120 ms.
10. No name on the connections figure touches the heading or the text column beside it, at any width: a name that would is placed on another side or left out. Server-made slots in `YearMap` and `FollowBill` carry keys, which the development overlay's two "Issues" on these pages asked for.

## Consequence

The outer nodes on a wide screen show no tip, because their names are drawn, so their party and district text is read only by opening the node. A new figure on these pages uses `approach`, `reach` and `latch` rather than its own hover state. `BillGraph`, `ConnectionsExplorer` and `StatuteWeb` are not changed here.
