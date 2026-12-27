/* SPDX-License-Identifier: GPL-2.0-only */
/* Host adapters for the pinned Linux name lookup; no regulator operations. */
#include <errno.h>
#include <libfdt.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define CHECK(x) do { if (!(x)) { fprintf(stderr, "check failed: %s:%d: %s\n", __FILE__, __LINE__, #x); exit(1); } } while (0)
struct device_node { int off; const char *name; };
struct device { const char *name; struct device_node *of_node; struct device *parent; };
struct regulator_consumer_supply { const char *dev_name, *supply; };
struct list_head { struct list_head *next; };
struct named { const char *name; };
struct regulator_dev { struct named *constraints, *desc; struct list_head list; struct device dev; };
struct regulator_init_data { int num_consumer_supplies; struct regulator_consumer_supply *consumer_supplies; };

#define LIST_HEAD(x) static struct list_head x = { &x }
LIST_HEAD(regulator_list);
LIST_HEAD(regulator_map_list);
static void list_add(struct list_head *entry, struct list_head *head) { entry->next = head->next; head->next = entry; }
#define list_for_each_entry(v, h, field) \
    for (struct list_head *it = (h)->next; it != (h) && \
          ((v) = (__typeof__(v))((char *)it - offsetof(__typeof__(*(v)), field)), 1); it = it->next)
#define kzalloc(n, flags) calloc(1, n)
#define devm_kzalloc(d, n, flags) ((void)(d), calloc(1, n))
#define kstrdup(s, flags) strdup(s)
#define kfree(p) free(p)
#define pr_debug(...) ((void)0)
#define dev_err(d, ...) ((void)(d))
#define dev_warn(d, ...) ((void)(d))
#define dev_name(d) ((d)->name)

static void *tree;
static struct device_node *nodes;
static int tree_size;
static int c1 = -1;
static const char *test_case;
static int is(const char *s) { return strcmp(test_case, s) == 0; }
static struct device_node *node_at(int off)
{
    if (off == -FDT_ERR_NOTFOUND) return NULL;
    CHECK(off >= 0 && off < tree_size && !(off % 4));
    struct device_node *n = &nodes[off / 4];
    n->off = off;
    n->name = fdt_get_name(tree, off, NULL);
    CHECK(n->name);
    return n;
}
#define for_each_child_of_node(p, c) \
    for ((c) = node_at(fdt_first_subnode(tree, (p)->off)); (c); (c) = node_at(fdt_next_subnode(tree, (c)->off)))
static struct device_node *of_get_child_by_name(struct device_node *n, const char *s)
{ return node_at(fdt_subnode_offset(tree, n->off, s)); }
static int of_get_child_count(struct device_node *n)
{
    struct device_node *c;
    int count = 0;
    for_each_child_of_node(n, c) count++;
    return count;
}
static int of_property_read_string(struct device_node *n, const char *key, const char **dst)
{
    int len;
    const char *s = fdt_getprop(tree, n->off, key, &len);
    /* Counterfactuals alter only one returned property, never the DTB. */
    if (n->off == c1 && is("scoped") && !strcmp(key, "regulator-consumer-device")) { *dst = "only.gpu"; return 0; }
    if (n->off == c1 && is("missing-supply") && !strcmp(key, "regulator-consumer-supply")) return -EINVAL;
    if (!s) { CHECK(len == -FDT_ERR_NOTFOUND); return -EINVAL; }
    CHECK(len > 0 && memchr(s, '\0', len));
    *dst = s;
    return 0;
}
/* All test consumers lack an OF node. A phandle attempt is a test failure. */
static struct device_node *of_get_regulator(struct device *d, const char *s)
{ (void)d; (void)s; fputs("unexpected phandle lookup\n", stderr); exit(1); }

#include "legacy.inc"

static int install_declared_aliases(struct regulator_dev *rdev, struct device_node *n)
{
    struct regulator_init_data data = {0}, *init_data = &data;
    struct device *dev = &rdev->dev;
    int i, ret;
    of_get_regulator_consumer_list(dev, n, &data.consumer_supplies, &data.num_consumer_supplies);
#include "install.inc"
    free(data.consumer_supplies);
    return 0;
unset_supplies:
    return ret;
}
static struct regulator_dev *lookup(struct device *dev, const char *s)
{ int ret = 0; return regulator_dev_lookup(dev, s, &ret); }

int main(int argc, char **argv)
{
    const char *stock = "/i2c@7000d000/tps65913/pmic/regulators";
    const char *ram = "/i2c@7000d000/tps65913@58/pmic/regulators";
    const char *entry = "/i2c@7000d000/tps65913/pmic/regulators/smps45/consumers/c1";
    CHECK(argc == 3);
    test_case = argv[1];
    CHECK(is("stock") || is("ram") || is("scoped") || is("missing-supply"));
    tree_size = atoi(argv[2]);  /* size of the digest-verified bytes on stdin */
    CHECK(tree_size > 0 && tree_size < 1024 * 1024);
    tree = malloc(tree_size);
    nodes = calloc((size_t)tree_size / 4 + 1, sizeof(*nodes));
    CHECK(tree && nodes && fread(tree, 1, tree_size, stdin) == (size_t)tree_size && getchar() == EOF);
    CHECK(fdt_check_full(tree, tree_size) == 0 && fdt_totalsize(tree) == (unsigned)tree_size);
    struct device_node *rails = node_at(fdt_path_offset(tree, is("ram") ? ram : stock));
    CHECK(rails);
    c1 = fdt_path_offset(tree, entry);
    CHECK(is("ram") ? c1 == -FDT_ERR_NOTFOUND : c1 >= 0);
    struct device_node *n;
    struct regulator_dev *smps45 = NULL;
    int count = 0;
    for_each_child_of_node(rails, n) {
        struct regulator_dev *r = calloc(1, sizeof(*r));
        struct named *names = calloc(2, sizeof(*names));
        CHECK(r && names);
        r->constraints = names;
        r->desc = names + 1;
        r->desc->name = n->name;
        of_property_read_string(n, "regulator-name", &r->constraints->name);
        CHECK(install_declared_aliases(r, n) == 0);
        if (!strcmp(n->name, "smps45")) smps45 = r;
        count++;
    }
    struct device named = { .name = "only.gpu" }, other = { .name = "other.gpu" };
    CHECK(lookup(NULL, "not_a_declared_supply") == NULL);
    if (is("ram")) {
        CHECK(count == 6 && !smps45 && !lookup(NULL, "vdd_gpu"));
        CHECK(lookup(NULL, "vdd_1v8_gen")); /* RAM direct-name positive control */
    } else {
        CHECK(smps45 && !strcmp(rdev_get_name(smps45), "vdd-gpu"));
        CHECK(lookup(NULL, "vdd-gpu") == smps45);
        CHECK(lookup(NULL, "vdd_gpu") == (is("stock") ? smps45 : NULL));
        CHECK(lookup(&other, "vdd_gpu") == (is("stock") ? smps45 : NULL));
        CHECK(lookup(&named, "vdd_gpu") == (is("missing-supply") ? NULL : smps45));
    }
    printf("%-14s %2d declared rails; NULL/vdd_gpu -> %s\n", test_case, count,
           lookup(NULL, "vdd_gpu") ? "smps45 (vdd-gpu)" : "no match");
    return 0;
}
