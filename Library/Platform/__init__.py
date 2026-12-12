"""
This environment's wiring: the data and callables the shared modules receive through their hooks.

The shared modules never import this package and it re-exports nothing; entry points and scripts
import the module they need from it directly, so each environment keeps its own copy and it never
crosses between them.
"""