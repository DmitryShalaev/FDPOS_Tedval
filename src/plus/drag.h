/* v0.2.7 src/math_view.c. The native picker and a paired zero arrow
   use the same latched baseline for the entire contact. */
typedef struct {
    unsigned delay[2];
    int original, trigger;
    unsigned char owner, view, axis, tap;
} Drag;
#define DRAG ((volatile Drag *)0x400240b8u)
_Static_assert(sizeof(Drag)==20 && __builtin_offsetof(Drag,tap)==19,"v0.2.7 drag record");
