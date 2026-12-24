"""Source of the private Colab cell assembled by prepare-document-colab.py."""

import importlib.metadata


def unpack_document_bundle(uploaded, workspace, *, restored=None):
    require(uploaded.is_file() and not uploaded.is_symlink() and 0 < uploaded.stat().st_size <= MAX_BUNDLE,
            "private_bundle_missing_or_oversized")
    data = uploaded.read_bytes()
    expected = DOCUMENT_BUNDLE_SHA if restored is None else restored["sha256"]
    members = DOCUMENT_MEMBER_SHAS if restored is None else restored["members"]
    require(sha(data) == expected, "private_bundle_sha_mismatch")
    entries = archive_members(data, MAX_BUNDLE, len(members))
    require(set(entries) == set(members) and all(
        sha(payload) == members[name] for name, payload in entries.items()
    ), "private_bundle_members_mismatch")
    source = archive_members(entries.pop("source.zip"), MAX_SOURCE, len(DOCUMENT_SOURCE_FILES))
    require(set(source) == set(DOCUMENT_SOURCE_FILES) and sha(source[LOCK]) == LOCK_SHA, "source_or_lock_mismatch")
    require(not set(source).intersection(entries), "private_bundle_source_overlap")
    root = workspace / "source"
    root.mkdir(mode=0o700)
    for name, payload in {**source, **entries}.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as stream:
            stream.write(payload)
    return root


def document_package(workspace, receipt, retrieval, answers, *, oracle=False):
    archive_path = workspace / f"{workspace.name}-results.zip"
    members = {}
    if retrieval is not None and retrieval.is_dir() and not retrieval.is_symlink() and not oracle:
        members.update({"rankings.json": (retrieval / "rankings.json", 2_000_000),
                        "query-embeddings.npy": (retrieval / "query-embeddings.npy", 400_000)})
        for part in retrieval.iterdir():
            if part.is_dir() and not part.is_symlink() and re.fullmatch("part-[0-9]{2,3}", part.name):
                for name in ("embeddings.npy", "index.faiss"):
                    members[f"retrieval/{part.name}/{name}"] = (part / name, 1_000_000)
    if answers is not None and answers.is_dir() and not answers.is_symlink():
        for file in answers.iterdir():
            if file.name == "answers.json" or re.fullmatch("q[0-9]{3}.json", file.name):
                members[f"generation/{file.name}"] = (file, 2_000_000)
    included = {}
    for name, (path, limit) in members.items():
        if not path.is_symlink() and path.is_file() and 0 < path.stat().st_size <= limit:
            included[name] = path
    if receipt["status"] == "completed":
        expected = {"generation/answers.json"}
        if not oracle:
            expected.update({"rankings.json", "query-embeddings.npy"})
            expected.update(f"retrieval/{part}/{filename}" for part in DOCUMENT_PARTS
                            for filename in ("embeddings.npy", "index.faiss"))
        if not expected <= included.keys():
            receipt.update(status="stopped", failure_code="required_result_files_missing")
    with ZipFile(archive_path, "x", compression=ZIP_DEFLATED) as archive:
        archive.writestr("run.json", json.dumps(receipt, indent=2))
        for name, path in sorted(included.items()):
            archive.write(path, name)
    return archive_path


def document_checkpoint(parent):
    receipt = read_receipt(parent / "retrieval-checkpoint.json")
    retrieval = parent / "retrieval"
    rankings = retrieval / "rankings.json"
    require(retrieval.is_dir() and not retrieval.is_symlink() and rankings.is_file()
            and not rankings.is_symlink() and 0 < rankings.stat().st_size <= 2_000_000
            and receipt == {"bundle_sha256": DOCUMENT_BUNDLE_SHA, "rankings_sha256": sha(rankings.read_bytes())},
            "document_retrieval_checkpoint_mismatch")
    ranking = read_receipt(rankings)
    require(ranking["completed"] is True and [part["id"] for part in ranking["parts"]] == DOCUMENT_PARTS,
            "document_retrieval_checkpoint_incomplete")
    artifacts = [(retrieval / "query-embeddings.npy", ranking["query_vectors_sha256"])]
    for part in ranking["parts"]:
        directory = retrieval / part["id"]
        require(directory.is_dir() and not directory.is_symlink(), "document_checkpoint_invalid_part")
        artifacts.extend([(directory / "index.faiss", part["index_sha256"]),
                          (directory / "embeddings.npy", part["vectors_sha256"])])
    for path, digest in artifacts:
        require(path.is_file() and not path.is_symlink() and 0 < path.stat().st_size <= 1_000_000
                and sha(path.read_bytes()) == digest, "document_checkpoint_artifact_mismatch")
    return retrieval


def document_workspace(name):
    require(isinstance(name, str) and re.fullmatch(r"pixelrag-document-[a-z0-9_]{8}", name),
            "document_resume_workspace_missing_or_invalid")
    path = CONTENT / name
    require(path.is_dir() and not path.is_symlink(), "document_resume_workspace_missing_or_invalid")
    return path


def candidate_cache_matches(root, workspace):
    candidate = workspace / "candidate"
    upstream = workspace / "upstream"
    if not all(path.is_dir() and not path.is_symlink() for path in (workspace, candidate, upstream)):
        return False
    data = (root / LOCK).read_bytes()
    require(sha(data) == LOCK_SHA, "source_or_lock_mismatch")
    locked = dict(re.findall(r"(?m)^([a-z0-9-]+)==([^\s]+)", data.decode("utf-8")))
    installed = {}
    try:
        for distribution in importlib.metadata.distributions(path=[str(candidate)]):
            name = re.sub(r"[-_.]+", "-", distribution.metadata["Name"].lower())
            if name in installed:
                return False
            installed[name] = distribution.version
        if installed != locked:
            return False
        pixelrag = list(importlib.metadata.distributions(name="pixelrag", path=[str(upstream)]))
        provenance = json.loads(pixelrag[0].read_text("direct_url.json") or "{}") if len(pixelrag) == 1 else {}
        return provenance["vcs_info"]["commit_id"] == UPSTREAM
    except (OSError, AttributeError, KeyError, TypeError, ValueError):
        return False


def document_dependencies(workspace, root, origin, *, install_missing=True):
    env = environment(workspace)
    installations = globals().setdefault("DOCUMENT_DEPENDENCY_WORKSPACES", {})
    paths = dict.fromkeys([origin, installations.get(LOCK_SHA),
                           *globals().get("DOCUMENT_RESTORED_WORKSPACES", {}).values(),
                           CONTENT / "pixelrag-gpu-clr4b95d"])
    for path in paths:
        if isinstance(path, Path) and path.parent == CONTENT and candidate_cache_matches(root, path):
            return candidate_environment(env, root, path), True
    require(install_missing, "document_cached_dependencies_unavailable")
    installed_env = install(workspace, root, env)
    installations[LOCK_SHA] = workspace
    return installed_env, False


def run_document_baseline(resume=""):
    workspace = colab_workspace("pixelrag-document-")
    diagnostics = {}
    files = colab_files(diagnostics)
    print(f"Private run workspace {workspace.name}", flush=True)
    receipt = {"status": "stopped", "mode": "retrieved", "bundle_sha256": DOCUMENT_BUNDLE_SHA,
               "production_pipeline_verified": False, "semantic_correctness_verified": False,
               "runtime_diagnostics": diagnostics}
    retrieval = answers = None
    try:
        print("1/4  Checking the T4 and verifying the single private upload", flush=True)
        origin = workspace
        if resume:
            runtime_host(diagnostics)
            origin = document_workspace(resume)
            retrieval = document_checkpoint(origin)
            receipt["resumed_from"] = resume
        else:
            receipt["hardware"] = hardware(workspace, diagnostics)
        upload = origin / "upload.zip"
        if not resume:
            require(callable(getattr(files, "upload_file", None)), "colab_upload_bridge_unavailable")
            files.upload_file(str(upload))
        root = unpack_document_bundle(upload, workspace)
        print("2/4  Preparing the pinned dependency profile", flush=True)
        env, receipt["reused_dependency_cache"] = document_dependencies(workspace, root, origin)
        if resume:
            receipt["hardware"] = hardware(workspace, diagnostics, env=env)
        offline = {**env, "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"}
        runner = [sys.executable, str(root / "notebooks/colab_document_eval.py")]
        input_args = ["--inputs", str(root / "inputs")]
        if retrieval is None:
            print("3/4  Verifying the embedding model, rendering all pages and freezing FAISS rankings", flush=True)
            embedding = model_snapshot(workspace, root, env, False, {})
            retrieval = workspace / "retrieval"
            run(workspace, "retrieval", [*runner, "retrieve", *input_args, "--snapshot", str(embedding),
                                          "--output", str(retrieval)], offline, 1800)
            rankings = retrieval / "rankings.json"
            require(rankings.is_file() and not rankings.is_symlink() and 0 < rankings.stat().st_size <= 2_000_000,
                    "completed_retrieval_missing_rankings")
            with (workspace / "retrieval-checkpoint.json").open("x", encoding="utf-8") as file:
                json.dump({"bundle_sha256": DOCUMENT_BUNDLE_SHA, "rankings_sha256": sha(rankings.read_bytes())}, file)
            retrieval = document_checkpoint(workspace)
        else:
            print("3/4  Reusing the verified retrieval checkpoint", flush=True)
        receipt["retrieval_checkpoint_sha256"] = sha((retrieval / "rankings.json").read_bytes())
        print("4/4  Verifying the generation model, answering and packaging private results", flush=True)
        generation = model_snapshot(workspace, root, env, True, {})
        answers = workspace / "baseline"
        run(workspace, "generation", [*runner, "generate", *input_args, "--snapshot", str(generation),
                                       "--retrieval", str(retrieval), "--output", str(answers)], offline, 1800)
        receipt["status"] = "completed"
        global DOCUMENT_RUN_CONTEXT
        DOCUMENT_RUN_CONTEXT = (retrieval, root, generation, offline)
        print(f"Baseline completed in workspace {workspace.name}. Review the private result ZIP.", flush=True)
    except Exception as error:
        receipt["failure_code"] = str(error) if isinstance(error, ValidationStopped) else type(error).__name__
        print(f"Stopped ({receipt['failure_code']}). Private evidence will be packaged.", flush=True)
    download_results(files, document_package(workspace, receipt, retrieval, answers))


def run_document_oracle(resume=""):
    workspace = colab_workspace("pixelrag-document-oracle-")
    diagnostics = {}
    files = colab_files(diagnostics)
    selection = workspace / "selection.json"
    output = workspace / "oracle"
    result = {"status": "stopped", "mode": "oracle", "bundle_sha256": DOCUMENT_BUNDLE_SHA,
              "production_pipeline_verified": False, "semantic_correctness_verified": False,
              "runtime_diagnostics": diagnostics}
    try:
        if resume:
            runtime_host(diagnostics)
            origin = document_workspace(resume)
            retrieval = document_checkpoint(origin)
            root = unpack_document_bundle(origin / "upload.zip", workspace)
            env, result["reused_dependency_cache"] = document_dependencies(workspace, root, origin, install_missing=False)
            result["hardware"] = hardware(workspace, diagnostics, env=env)
            snapshot = model_snapshot(workspace, root, env, True, {})
            offline = {**env, "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"}
            result["resumed_from"] = resume
        else:
            require("DOCUMENT_RUN_CONTEXT" in globals(), "baseline_runtime_unavailable")
            retrieval, root, snapshot, offline = DOCUMENT_RUN_CONTEXT
        print("Upload the separate selection-only JSON prepared from the verified baseline rankings.", flush=True)
        require(callable(getattr(files, "upload_file", None)), "colab_upload_bridge_unavailable")
        files.upload_file(str(selection))
        run(workspace, "oracle", [sys.executable, str(root / "notebooks/colab_document_eval.py"),
                                  "generate", "--inputs", str(root / "inputs"), "--snapshot", str(snapshot),
                                  "--retrieval", str(retrieval), "--oracle", str(selection),
                                  "--output", str(output)], offline, 1800)
        result["status"] = "completed"
    except Exception as error:
        result["failure_code"] = str(error) if isinstance(error, ValidationStopped) else type(error).__name__
        print(f"Stopped ({result['failure_code']}). Private evidence will be packaged.", flush=True)
    download_results(files, document_package(workspace, result, None, output, oracle=True))


def document_followup_step(workspace, mode, runner, inputs, snapshot, retrieval, offline, selection, receipt):
    workspace.mkdir(mode=0o700)
    output = workspace / "generation"
    result = {**receipt, "status": "stopped", "mode": mode}
    interrupted = False
    try:
        if "failure_code" not in result:
            result["last_stage"] = mode
            plan = workspace / "selection.json"
            with plan.open("x", encoding="utf-8") as stream:
                json.dump(selection, stream)
            print(f"Generating {len(selection['selection'])} cases ({mode})", flush=True)
            flag = {"oracle": "--oracle", "contract_retry": "--contract-retry", "candidate_4b": "--candidate-4b",
                    "held_out_2b": "--held-out-2b"}[mode]
            extra = ["--download-candidate"] if mode == "candidate_4b" else []
            if receipt.get("input_mode") == "restored_bundle":
                extra.append("--restored-evidence")
            if "generation_dependencies" in receipt:
                extra.append("--requalified")
            run(workspace, mode, [sys.executable, str(runner), "generate", "--inputs", str(inputs),
                                  "--snapshot", str(snapshot), "--retrieval", str(retrieval),
                                  flag, str(plan), "--output", str(output), *extra], offline, 1800)
            result["status"] = "completed"
    except (Exception, KeyboardInterrupt) as error:
        interrupted = isinstance(error, KeyboardInterrupt)
        result["failure_code"] = followup_failure(error)
        print(f"Stopped {mode} ({result['failure_code']})", flush=True)
    return document_package(workspace, result, None, output, oracle=True), interrupted


def followup_failure(error):
    if isinstance(error, KeyboardInterrupt):
        return "interrupted"
    return str(error) if isinstance(error, ValidationStopped) else type(error).__name__


def run_document_contract_retry(resume, selection, baseline_digest, runner_source, *, oracle_selection=None,
                                candidate_manifest=None, candidate_selection=None, restored=None,
                                candidate_split="development", requalified_pair=False):
    require((candidate_selection is None or candidate_manifest is not None and oracle_selection is not None)
            and (candidate_manifest is None or oracle_selection is None or candidate_selection is not None),
            "followup_selection_missing")
    require(candidate_split == "development" or (
        candidate_split == "held_out" and candidate_manifest is not None and oracle_selection is None
    ), "invalid_candidate_split")
    require(not requalified_pair or (candidate_split == "held_out" and restored is not None and not resume),
            "requalified_pair_requires_portable_held_out")
    plans = {}
    if oracle_selection is not None:
        plans["oracle"] = oracle_selection
    if candidate_manifest is None or candidate_selection is not None:
        plans["contract_retry"] = selection
    if requalified_pair:
        plans["held_out_2b"] = selection
    if candidate_manifest is not None:
        plans["candidate_4b"] = candidate_selection if candidate_selection is not None else selection
    workspace = colab_workspace("pixelrag-document-followups-")
    print(f"Private follow-up workspace: {workspace}", flush=True)
    diagnostics = {}
    files = colab_files(diagnostics)
    receipt = {"bundle_sha256": DOCUMENT_BUNDLE_SHA, "production_pipeline_verified": False,
               "semantic_correctness_verified": False, "runtime_diagnostics": diagnostics,
               "last_stage": "runtime_host"}
    if requalified_pair:
        receipt["generation_dependencies"] = {"id": PROFILE, "lock_sha256": LOCK_SHA}
    root = retrieval = env = offline = followup_runner = None
    try:
        print("Verifying the original checkpoint and cached experiment inputs", flush=True)
        runtime_host(diagnostics)
        receipt["last_stage"] = "original_checkpoint"
        origin = None
        if not requalified_pair:
            try:
                origin = document_workspace(resume)
                retrieval = document_checkpoint(origin)
                baseline = origin / "baseline" / "answers.json"
                require(baseline.parent.is_dir() and not baseline.parent.is_symlink()
                        and baseline.is_file() and not baseline.is_symlink() and 0 < baseline.stat().st_size <= 2_000_000
                        and sha(baseline.read_bytes()) == baseline_digest, "retry_baseline_answers_changed")
            except (ValidationStopped, OSError, ValueError, KeyError, TypeError) as error:
                if restored is None:
                    raise
                receipt["cached_checkpoint_unavailable"] = followup_failure(error)
                origin = None
        fresh = origin is None
        receipt["input_mode"] = "restored_bundle" if fresh else "cached_workspace"
        if fresh:
            receipt["last_stage"] = "fresh_hardware"
            receipt["hardware"] = hardware(workspace, diagnostics)
            receipt["last_stage"] = "restore_upload"
            saved_workspaces = globals().setdefault("DOCUMENT_RESTORED_WORKSPACES", {})
            cached = saved_workspaces.get(restored["sha256"])
            reuse = (isinstance(cached, Path) and cached.parent == CONTENT
                     and cached.is_dir() and not cached.is_symlink())
            origin = cached if reuse else workspace
            uploaded = origin / "upload.zip"
            if reuse:
                print("Reusing the saved private upload in this notebook runtime.", flush=True)
            else:
                require(callable(getattr(files, "upload_file", None)), "colab_upload_bridge_unavailable")
                print("Choose the verified private follow-up input ZIP.", flush=True)
                files.upload_file(str(uploaded))
            root = unpack_document_bundle(uploaded, workspace, restored=restored)
            receipt["restoration_bundle_sha256"] = restored["sha256"]
            receipt["reused_restored_upload"] = reuse
            retrieval = root / "retrieval"
        ranking_file = retrieval / "rankings.json"
        require(ranking_file.is_file() and not ranking_file.is_symlink() and 0 < ranking_file.stat().st_size <= 2_000_000,
                "followup_rankings_missing")
        ranking_digest = sha(ranking_file.read_bytes())
        require(all(ranking_digest == plan["ranking_sha256"] for plan in plans.values()),
                "followup_rankings_changed")
        receipt["baseline_answers_sha256"] = baseline_digest
        if not fresh:
            receipt["last_stage"] = "private_bundle"
            root = unpack_document_bundle(origin / "upload.zip", workspace)
        receipt["last_stage"] = "cached_dependencies"
        env, receipt["reused_dependency_cache"] = document_dependencies(
            workspace, root, origin, install_missing=restored is not None)
        if fresh and not reuse:
            saved_workspaces[restored["sha256"]] = workspace
        receipt["last_stage"] = "cuda_probe"
        probe_dir = workspace / "candidate-preflight"
        probe_dir.mkdir(mode=0o700)
        receipt["hardware"] = hardware(probe_dir, diagnostics, env=env)
        offline = {**env, "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"}
        if restored is not None:
            receipt["last_stage"] = "locked_candidate_preflight"
            result = stdout_receipt(run(probe_dir, "locked_preflight", [sys.executable, str(root / "notebooks/colab_t4.py"),
                                    "--dependency-profile", PROFILE, "--preflight"], offline, 150), diagnostics)
            require(result["dependency_profile"] == {"id": PROFILE, "lock_sha256": LOCK_SHA}
                    and result["selected_dtype"] == "float16", "candidate_preflight_receipt_mismatch")
            receipt["locked_preflight"] = result
        followup_runner = root / "notebooks" / "colab_document_followup.py"
        with followup_runner.open("xb") as stream:
            stream.write(runner_source)
    except (Exception, KeyboardInterrupt) as error:
        receipt["failure_code"] = followup_failure(error)
        print(f"Stopped ({receipt['failure_code']}). Private evidence will be packaged.", flush=True)

    snapshot = None
    baseline_receipt = {**receipt, "snapshot_diagnostics": {}}
    if "failure_code" not in receipt and any(mode in plans for mode in ("oracle", "contract_retry", "held_out_2b")):
        try:
            baseline_receipt["last_stage"] = "baseline_snapshot"
            snapshot = model_snapshot(workspace, root, env, True, baseline_receipt["snapshot_diagnostics"])
        except (Exception, KeyboardInterrupt) as error:
            baseline_receipt["failure_code"] = followup_failure(error)
            if isinstance(error, KeyboardInterrupt):
                receipt["failure_code"] = "interrupted"
    archives = {}
    for mode, plan in plans.items():
        stage_receipt = baseline_receipt
        if mode == "held_out_2b":
            stage_receipt = {**baseline_receipt, "candidate_split": candidate_split}
        if mode == "candidate_4b":
            stage_receipt = {**receipt, "candidate_split": candidate_split}
            if "failure_code" not in receipt:
                try:
                    stage_receipt["last_stage"] = "candidate_manifest"
                    manifest = json.loads(candidate_manifest)
                    revision = manifest["revision"]
                    require(re.fullmatch(r"[0-9a-f]{40}", revision), "invalid_candidate_snapshot_revision")
                    with (root / "notebooks/vlm-candidate-qwen3-vl-4b.json").open("xb") as stream:
                        stream.write(candidate_manifest)
                    snapshot = CONTENT / "pixelrag-candidate-models" / revision
                except (Exception, KeyboardInterrupt) as error:
                    stage_receipt["failure_code"] = followup_failure(error)
        name = mode.replace("_", "-")
        archives[f"{name}.zip"], interrupted = document_followup_step(
            workspace / name, mode, followup_runner, root / "inputs" if root is not None else None,
            snapshot, retrieval, offline, plan, stage_receipt)
        if interrupted:
            receipt["failure_code"] = baseline_receipt["failure_code"] = "interrupted"
    if len(archives) == 1:
        archive_path = next(iter(archives.values()))
    else:
        archive_path = workspace / f"{workspace.name}-results.zip"
        with ZipFile(archive_path, "x") as archive:
            for name, result in archives.items():
                archive.write(result, name)
    download_results(files, archive_path)
