# 0746 Start statute ancestor walks at linked cites

## Context

The old walk started at every live non-root node. California had only 24,962 linked cites among 161,750 nodes.

## Decision

Start each jurisdiction’s recursive walk at the distinct linked cites joined to their live nodes. Keep the existing parent traversal and update.

## Consequence

Unlinked nodes still serve as parents. Only chains that no link could use disappear. Missing or removed nodes still stop the walk, and unchanged arrays cause no write.
