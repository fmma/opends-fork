/* SPDX-License-Identifier: BSD-3-Clause */
/*
 * The aisio backend's reading of its environment, on a table of stub
 * accelerator ops: it needs no drive and no accelerator.
 */
#define _GNU_SOURCE

#include "aisio/opends_aisio_config.h"
#include "accel/opends_accel.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int failures;

static void
check(int cond, const char *msg)
{
	printf("  %-52s %s\n", msg, cond ? "ok" : "FAIL");
	if (!cond) {
		failures++;
	}
}

static int
stub_load(void)
{
	return 0;
}

static int
stub_host_pin(void *host, size_t bytes, opends_accel_devptr_t *dptr)
{
	(void)host;
	(void)bytes;
	(void)dptr;
	return 0;
}

static void
stub_host_unpin(void *host)
{
	(void)host;
}

static int
stub_copy_to_dev_async(void *dst, const void *src, size_t bytes)
{
	(void)dst;
	(void)src;
	(void)bytes;
	return 0;
}

static int
stub_copy_from_dev_async(void *dst, const void *src, size_t bytes,
                         opends_accel_stream_t s)
{
	(void)dst;
	(void)src;
	(void)bytes;
	(void)s;
	return 0;
}

static int
stub_stream_value32(opends_accel_stream_t s, opends_accel_devptr_t addr,
                    uint32_t value)
{
	(void)s;
	(void)addr;
	(void)value;
	return 0;
}

static int
stub_stage_stream(opends_accel_devptr_t desc, opends_accel_devptr_t turn,
                  opends_accel_devptr_t landed, opends_accel_stream_t stream)
{
	(void)desc;
	(void)turn;
	(void)landed;
	(void)stream;
	return 0;
}

static bool
stub_ptr_is_dev(const void *ptr)
{
	(void)ptr;
	return true;
}

static struct opends_accel_ops stub_ops = {
        .load = stub_load,
        .ptr_is_dev = stub_ptr_is_dev,
        .host_pin = stub_host_pin,
        .host_unpin = stub_host_unpin,
        .copy_to_dev_async = stub_copy_to_dev_async,
        .copy_from_dev_async = stub_copy_from_dev_async,
        .stream_write_value32 = stub_stream_value32,
        .stream_wait_value32_geq = stub_stream_value32,
        .stage_stream = stub_stage_stream,
};

const struct opends_accel_ops *const opends_accel = &stub_ops;

/* Read the configuration with the worker setting as given; NULL unsets it. */
static int
read_cfg_mode(struct aisio_config *cfg, int n_devices, const char *per_drive,
              bool fabrics)
{
	if (per_drive) {
		setenv("OPENDS_AISIO_WORKERS_PER_DRIVE", per_drive, 1);
	} else {
		unsetenv("OPENDS_AISIO_WORKERS_PER_DRIVE");
	}
	return opends_aisio_config_read(cfg, n_devices, fabrics);
}

static int
read_cfg(struct aisio_config *cfg, int n_devices, const char *per_drive)
{
	return read_cfg_mode(cfg, n_devices, per_drive, false);
}

static void
test_default(void)
{
	struct aisio_config cfg;
	int err;

	err = read_cfg(&cfg, 1, NULL);
	check(err == 0 && cfg.workers_per_drive[OPENDS_MEM_GPU] == 2 &&
	              cfg.n_workers == 2 && cfg.gpu_ordinal == -1,
	      "default: two workers for the current GPU");
	err = read_cfg(&cfg, 3, NULL);
	check(err == 0 && cfg.n_workers == 6,
	      "default on three devices: two workers each");
}

static void
test_workers_per_drive(void)
{
	struct aisio_config cfg;
	int err;

	err = read_cfg(&cfg, 2, "gpu0=3");
	check(err == 0 && cfg.n_workers == 6 && cfg.gpu_ordinal == 0,
	      "gpu0=3 on two devices: six workers");
	check(opends_aisio_config_gpu(&cfg, 0) == 0, "gpu0 on GPU 0 accepted");
	check(opends_aisio_config_gpu(&cfg, 1) < 0, "gpu0 on GPU 1 refused");

	err = read_cfg(&cfg, 1, "gpu=4");
	check(err == 0 && cfg.n_workers == 4 && cfg.gpu_ordinal == -1,
	      "gpu=4: four workers for the current GPU");
	check(opends_aisio_config_gpu(&cfg, 1) == 0, "gpu on any GPU accepted");

	err = read_cfg(&cfg, 1, "gpu0=16");
	check(err == 0 && cfg.n_workers == 16, "16 workers on a drive");
	err = read_cfg(&cfg, 1, "gpu0=17");
	check(err < 0, "more than 16 workers on a drive refused");
	err = read_cfg(&cfg, 1, "gpu0");
	check(err < 0, "a key with no count refused");
	err = read_cfg(&cfg, 1, "gpu0=0");
	check(err < 0, "a row with no workers refused");
	err = read_cfg(&cfg, 1, "gpux=1");
	check(err < 0, "a malformed ordinal refused");
	err = read_cfg(&cfg, 1, "disk=2");
	check(err < 0, "an unknown key refused");
}

static void
test_cpu_workers(void)
{
	struct aisio_config cfg;
	int err;

	err = read_cfg(&cfg, 2, NULL);
	check(err == 0 && cfg.workers_per_drive[OPENDS_MEM_CPU] == 0 &&
	              cfg.n_workers == 4,
	      "CPU memory is off by default");
	err = read_cfg(&cfg, 2, "gpu0=1,cpu0=2");
	check(err == 0 && cfg.n_workers == 6,
	      "gpu0=1,cpu0=2 on two devices: six workers");
	err = read_cfg(&cfg, 1, "gpu0=3,cpu=1");
	check(err == 0 && cfg.workers_per_drive[OPENDS_MEM_CPU] == 1 &&
	              cfg.n_workers == 4,
	      "cpu alone is cpu0");
	err = read_cfg(&cfg, 1, "gpu0=2,cpu0=0");
	check(err == 0 && cfg.workers_per_drive[OPENDS_MEM_CPU] == 0 &&
	              cfg.n_workers == 2,
	      "a count of zero gives the memory no workers");
	err = read_cfg(&cfg, 1, "cpu0=2");
	check(err < 0, "a row that does not name the GPU refused");
	err = read_cfg(&cfg, 1, "gpu0=0,cpu0=0");
	check(err < 0, "a row with no workers in both memories refused");
	err = read_cfg(&cfg, 1, "gpu0=2,cpu1=2");
	check(err < 0, "another node than cpu0 refused");
	err = read_cfg(&cfg, 1, "gpu0=2,cpu0=16");
	check(err == 0 && cfg.n_workers == 18, "16 CPU workers on a drive");
	err = read_cfg(&cfg, 1, "gpu0=2,cpu0=17");
	check(err < 0, "more than 16 CPU workers on a drive refused");
}

/* A driver without GPU workers reads no accelerator op, and ptr_is_dev is
 * wanted only where both memories have workers. */
static void
test_cpu_only(void)
{
	struct opends_accel_ops saved = stub_ops;
	struct aisio_config cfg;
	int err;

	err = read_cfg(&cfg, 2, "gpu0=0,cpu0=2");
	check(err == 0 && cfg.workers_per_drive[OPENDS_MEM_GPU] == 0 &&
	              cfg.workers_per_drive[OPENDS_MEM_CPU] == 2 &&
	              cfg.n_workers == 4,
	      "gpu0=0,cpu0=2 on two devices: four CPU workers");
	err = read_cfg(&cfg, 1, "gpu=0,cpu=1");
	check(err == 0 && cfg.n_workers == 1, "gpu=0 names the GPU too");

	memset(&stub_ops, 0, sizeof(stub_ops));
	err = read_cfg(&cfg, 1, "gpu0=0,cpu0=2");
	check(err == 0, "CPU workers alone need no accelerator op");
	err = read_cfg(&cfg, 1, "gpu0=1");
	check(err < 0, "GPU workers without their accelerator ops refused");

	stub_ops = saved;
	stub_ops.ptr_is_dev = NULL;
	err = read_cfg(&cfg, 1, "gpu0=1,cpu0=2");
	check(err < 0, "both memories without ptr_is_dev refused");
	err = read_cfg(&cfg, 1, "gpu0=1");
	check(err == 0, "GPU workers alone need no ptr_is_dev");
	stub_ops = saved;
}

static void
test_fabrics(void)
{
	struct aisio_fabrics_target t[2];
	struct aisio_config cfg;
	int err;
	int n;

	unsetenv("OPENDS_AISIO_FABRICS");
	err = opends_aisio_config_fabrics(t, 2, &n);
	check(err == 0 && n == 0, "no fabrics targets by default");
	setenv("OPENDS_AISIO_FABRICS",
	       "10.0.0.1:4420/nqn.a,10.0.0.2:4420/nqn.b", 1);
	err = opends_aisio_config_fabrics(t, 2, &n);
	check(err == 0 && n == 2 && !strcmp(t[0].traddr, "10.0.0.1:4420") &&
	              !strcmp(t[0].subnqn, "nqn.a") &&
	              !strcmp(t[1].subnqn, "nqn.b"),
	      "two fabrics targets, in order");
	err = opends_aisio_config_fabrics(t, 1, &n);
	check(err < 0, "more targets than the driver takes refused");
	setenv("OPENDS_AISIO_FABRICS", "10.0.0.1:4420", 1);
	err = opends_aisio_config_fabrics(t, 2, &n);
	check(err < 0, "a target without a subsystem refused");
	unsetenv("OPENDS_AISIO_FABRICS");

	err = read_cfg_mode(&cfg, 2, "gpu0=0,cpu0=2", true);
	check(err == 0 && cfg.workers_per_drive[OPENDS_MEM_GPU] == 0 &&
	              cfg.n_workers == 4,
	      "fabrics: gpu0=0,cpu0=2 on two targets is four CPU workers");
	err = read_cfg_mode(&cfg, 1, NULL, true);
	check(err < 0, "fabrics: the default row refused");
	err = read_cfg_mode(&cfg, 1, "gpu0=2,cpu0=2", true);
	check(err < 0, "fabrics: GPU workers refused");
	err = read_cfg_mode(&cfg, 1, "cpu0=2", true);
	check(err < 0, "fabrics: cpu0=2 alone refused");
}

int
main(void)
{
	test_default();
	test_workers_per_drive();
	test_cpu_workers();
	test_cpu_only();
	test_fabrics();

	if (failures) {
		fprintf(stderr, "%d check(s) failed\n", failures);
		return 1;
	}
	printf("all ok\n");
	return 0;
}
