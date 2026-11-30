"""Source of the private Colab cell assembled by prepare-document-colab.py."""


def unpack_document_bundle(uploaded, workspace):
    require(uploaded.is_file() and not uploaded.is_symlink() and 0 < uploaded.stat().st_size <= MAX_BUNDLE,
            "private_bundle_missing_or_oversized")
    data = uploaded.read_bytes()
    require(sha(data) == DOCUMENT_BUNDLE_SHA, "private_bundle_sha_mismatch")
    entries = archive_members(data, MAX_BUNDLE, len(DOCUMENT_MEMBER_SHAS))
    require(set(entries) == set(DOCUMENT_MEMBER_SHAS) and all(
        sha(payload) == DOCUMENT_MEMBER_SHAS[name] for name, payload in entries.items()
    ), "private_bundle_members_mismatch")
    source = archive_members(entries.pop("source.zip"), MAX_SOURCE, len(DOCUMENT_SOURCE_FILES))
    require(set(source) == set(DOCUMENT_SOURCE_FILES) and sha(source[LOCK]) == LOCK_SHA, "source_or_lock_mismatch")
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


def document_dependencies(workspace, root, origin, *, install_missing=True):
    def cached(path):
        return all((path / name).is_dir() and not (path / name).is_symlink() for name in ("candidate", "upstream"))

    env = environment(workspace)
    if cached(origin):
        return candidate_environment(env, root, origin), True
    reusable = CONTENT / "pixelrag-gpu-clr4b95d"
    if cached(reusable):
        return candidate_environment(env, root, previous_workspace(str(reusable))), True
    require(install_missing, "document_cached_dependencies_unavailable")
    return install(workspace, root, env), False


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
    try:
        if "failure_code" not in result:
            plan = workspace / "selection.json"
            with plan.open("x", encoding="utf-8") as stream:
                json.dump(selection, stream)
            print(f"Generating {len(selection['selection'])} cases ({mode})", flush=True)
            flag = {"oracle": "--oracle", "contract_retry": "--contract-retry", "candidate_4b": "--candidate-4b"}[mode]
            extra = ["--download-candidate"] if mode == "candidate_4b" else []
            run(workspace, mode, [sys.executable, str(runner), "generate", "--inputs", str(inputs),
                                  "--snapshot", str(snapshot), "--retrieval", str(retrieval),
                                  flag, str(plan), "--output", str(output), *extra], offline, 1800)
            result["status"] = "completed"
    except Exception as error:
        result["failure_code"] = str(error) if isinstance(error, ValidationStopped) else type(error).__name__
        print(f"Stopped {mode} ({result['failure_code']})", flush=True)
    return document_package(workspace, result, None, output, oracle=True)


def run_document_contract_retry(resume, selection, baseline_digest, runner_source, *, oracle_selection=None,
                                candidate_manifest=None):
    require(oracle_selection is None or candidate_manifest is None, "followup_modes_are_exclusive")
    mode = "candidate_4b" if candidate_manifest is not None else "contract_retry"
    workspace = colab_workspace("pixelrag-document-followups-")
    diagnostics = {}
    files = colab_files(diagnostics)
    receipt = {"bundle_sha256": DOCUMENT_BUNDLE_SHA, "production_pipeline_verified": False,
               "semantic_correctness_verified": False, "runtime_diagnostics": diagnostics}
    root = snapshot = retrieval = offline = retry_runner = None
    try:
        print("Verifying the original checkpoint and cached experiment inputs", flush=True)
        runtime_host(diagnostics)
        origin = document_workspace(resume)
        retrieval = document_checkpoint(origin)
        ranking_digest = sha((retrieval / "rankings.json").read_bytes())
        require(ranking_digest == selection["ranking_sha256"]
                and (oracle_selection is None or ranking_digest == oracle_selection["ranking_sha256"]),
                "followup_rankings_changed")
        baseline = origin / "baseline" / "answers.json"
        require(baseline.parent.is_dir() and not baseline.parent.is_symlink()
                and baseline.is_file() and not baseline.is_symlink() and 0 < baseline.stat().st_size <= 2_000_000
                and sha(baseline.read_bytes()) == baseline_digest, "retry_baseline_answers_changed")
        receipt["baseline_answers_sha256"] = baseline_digest
        root = unpack_document_bundle(origin / "upload.zip", workspace)
        env, receipt["reused_dependency_cache"] = document_dependencies(workspace, root, origin, install_missing=False)
        receipt["hardware"] = hardware(workspace, diagnostics, env=env)
        if candidate_manifest is None:
            snapshot = model_snapshot(workspace, root, env, True, {})
        else:
            manifest = json.loads(candidate_manifest)
            revision = manifest["revision"]
            require(re.fullmatch(r"[0-9a-f]{40}", revision), "invalid_candidate_snapshot_revision")
            with (root / "notebooks/vlm-candidate-qwen3-vl-4b.json").open("xb") as stream:
                stream.write(candidate_manifest)
            snapshot = CONTENT / "pixelrag-candidate-models" / revision
        offline = {**env, "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"}
        retry_runner = root / "notebooks" / "colab_document_contract_retry.py"
        with retry_runner.open("xb") as stream:
            stream.write(runner_source)
    except Exception as error:
        receipt["failure_code"] = str(error) if isinstance(error, ValidationStopped) else type(error).__name__
        print(f"Stopped ({receipt['failure_code']}). Private evidence will be packaged.", flush=True)

    inputs = root / "inputs" if root is not None else None
    if oracle_selection is not None:
        oracle_runner = root / "notebooks/colab_document_eval.py" if root is not None else None
        oracle = document_followup_step(workspace / "oracle", "oracle", oracle_runner, inputs, snapshot,
                                        retrieval, offline, oracle_selection, receipt)
    retry = document_followup_step(workspace / mode.replace("_", "-"), mode, retry_runner, inputs, snapshot,
                                   retrieval, offline, selection, receipt)
    if oracle_selection is None:
        download_results(files, retry)
    else:
        archive_path = workspace / f"{workspace.name}-results.zip"
        with ZipFile(archive_path, "x") as archive:
            archive.write(oracle, "oracle.zip")
            archive.write(retry, "contract-retry.zip")
        download_results(files, archive_path)
