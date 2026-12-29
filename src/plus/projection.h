/* Position of the display centre relative to each bank's trigger and
   the sample spacing per screen column, in signed Q16 samples. */
#ifndef PLUS_PROJECTION_H
#define PLUS_PROJECTION_H
struct projection {
    long long offset;
    int step;
};
void project_axis(struct projection *axis, unsigned tr, unsigned z);
#endif
