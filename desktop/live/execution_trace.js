(() => {
    "use strict";

    /*
     * build 返回 { parallel, decision, branches }。parallel 是并行上限整数，
     * decision 是手动确认编号正整数，省略时为 null。branches 按最终分工排序。
     * 每支包含以下字段：
     * - key、requestId、plannedModel 为字符串，分别来自最终分工编号、末次请求、
     *   最终分工模型。depends 为直接上游编号字符串数组。proposedModel 为同编号
     *   初始建议模型字符串，建议中无该编号时为 null。
     * - queue 含 node、model、state 字符串，以及 queued_at、admitted_at 时间。
     * - job 含 node、model、status 字符串及 used、cached 整数，分别为非缓存与缓存用量。
     *   job.receipts.started 含 at 时间、host_start 宿主秒整数。
     *   job.receipts.finished 含 at 时间、host_end 宿主秒整数、outcome 字符串、
     *   process_closed 布尔值。
     *   job.receipts.thread 含 model、effort、workspace、sandbox、reviewer、
     *   provider、login 字符串及 network 布尔值。
     *   job.receipts.sandbox 含 engine、workspace 字符串及 own_write、peer_denied、
     *   main_denied、network 布尔值，inputs_readonly 为 SHA-256 字符串数组。
     * - handoff 含 at 时间与 files 数组，每项含 branch、job、path、sha256 字符串。
     *   无直接上游且无交接记录时为 null。有记录时保留，包括根分支的记录。
     * - changes 是最终改动数组，每项含 path、after 字符串，after 为 SHA-256。
     * 所有时间均保留原样的六位微秒 UTC 字符串，可直接按字典序比较。
     * 除上述 null 约定外，缺少必需字段、结构缺损或关联不唯一时抛出中文异常。
     * 输出对象和数组均为新建，证据值保持各自来源。
     */

    const isObject = value => value !== null && typeof value === "object" && !Array.isArray(value);
    const isString = value => typeof value === "string";
    const isIdentifier = value => isString(value) && value.length > 0;
    const isBoolean = value => typeof value === "boolean";
    const isInteger = Number.isInteger;
    const isArray = Array.isArray;
    const has = (record, key) => Object.prototype.hasOwnProperty.call(record, key);
    const isTime = value => isString(value) && value.length === 27 &&
        /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z$/.test(value);
    const isDigest = value => isString(value) && /^[0-9a-fA-F]{64}$/.test(value);
    const isHandoffDigest = value => isString(value) && /^[0-9a-f]{64}$/.test(value);

    function read(record, key, label, accepts) {
        if (!isObject(record) || !has(record, key) || !accepts(record[key])) {
            throw new Error(`${label}缺失或格式错误`);
        }
        return record[key];
    }

    function select(record, label, fields) {
        return Object.fromEntries(Object.entries(fields).map(([key, accepts]) => [
            key, read(record, key, `${label}.${key}`, accepts),
        ]));
    }

    function copyList(record, key, label, accepts) {
        return read(record, key, label, isArray).map(value => {
            if (!accepts(value)) {
                throw new Error(`${label}格式错误`);
            }
            return value;
        });
    }

    function findRequest(records, requestId, key, label) {
        const matches = records.filter(record => isObject(record) &&
            has(record, "request_id") && record.request_id === requestId);
        if (matches.length !== 1) {
            throw new Error(`${label}关联${matches.length === 0 ? "缺失" : "重复"}`);
        }
        const [record] = matches;
        if (read(record, "node", `${label}.node`, isIdentifier) !== key) {
            throw new Error(`${label}分支编号不符`);
        }
        return record;
    }

    function copyJob(job) {
        const receipts = read(job, "receipts", "回执", isObject);
        const sandbox = read(receipts, "sandbox", "隔离回执", isObject);
        return {
            ...select(job, "回合", {
                node: isIdentifier, model: isString, status: isString, used: isInteger, cached: isInteger,
            }),
            receipts: {
                started: select(receipts.started, "开始回执", { at: isTime, host_start: isInteger }),
                finished: select(receipts.finished, "结束回执", {
                    at: isTime, host_end: isInteger, outcome: isString, process_closed: isBoolean,
                }),
                thread: select(receipts.thread, "线程回执", {
                    model: isString, effort: isString, workspace: isString, sandbox: isString,
                    network: isBoolean, reviewer: isString, provider: isString, login: isString,
                }),
                sandbox: {
                    ...select(sandbox, "隔离回执", {
                        engine: isString, workspace: isString, own_write: isBoolean,
                        peer_denied: isBoolean, main_denied: isBoolean, network: isBoolean,
                    }),
                    inputs_readonly: copyList(sandbox, "inputs_readonly", "只读输入摘要", isDigest),
                },
            },
        };
    }

    function copyHandoff(handoffs, requestId, depends) {
        if (depends.length === 0 && !has(handoffs, requestId)) {
            return null;
        }
        const handoff = read(handoffs, requestId, "交接记录", isObject);
        return {
            at: read(handoff, "at", "交接时间", isTime),
            files: read(handoff, "files", "交接文件", isArray).map(file => select(file, "交接文件", {
                branch: isIdentifier, job: isIdentifier, path: isString, sha256: isHandoffDigest,
            })),
        };
    }

    function build(f, jobs, queue) {
        if (!isObject(f) || f.phase !== "accepted") {
            throw new Error("协作尚未验收");
        }
        if (!isArray(jobs) || !isArray(queue)) {
            throw new Error("回合或队列列表缺失");
        }

        const team = read(f, "team", "分工", isObject);
        const development = read(f, "development", "开发记录", isObject);
        const nodes = read(f, "nodes", "分支记录", isObject);
        const rows = read(team, "rows", "最终分工", value => isArray(value) && value.length > 0);
        const proposed = read(team, "proposed", "初始建议", isArray);
        const decision = has(team, "decision")
            ? read(team, "decision", "手动确认编号", value => isInteger(value) && value > 0)
            : null;
        const handoffs = has(team, "handoffs") ? read(team, "handoffs", "交接记录表", isObject) : {};
        const parallel = read(development, "parallel", "并行上限", isInteger);
        const changes = read(development, "changes", "最终改动表", isObject);
        const proposedModels = new Map();
        const latestRequests = new Set();

        for (const row of proposed) {
            const key = read(row, "key", "初始建议编号", isIdentifier);
            if (proposedModels.has(key)) {
                throw new Error("初始建议编号重复");
            }
            proposedModels.set(key, read(row, "model", "初始建议模型", isString));
        }

        const branches = rows.map(row => {
            const key = read(row, "key", "最终分工编号", isIdentifier);
            const node = read(nodes, key, "分支记录", isObject);
            const requests = read(node, "jobs", "分支请求列表", isArray);
            const requestId = requests[requests.length - 1];
            if (!isIdentifier(requestId)) {
                throw new Error("末次请求编号缺失或格式错误");
            }
            if (latestRequests.has(requestId)) {
                throw new Error("分支末次请求编号重复");
            }
            latestRequests.add(requestId);

            const depends = copyList(row, "depends", "直接上游编号", isIdentifier);
            const job = findRequest(jobs, requestId, key, "回合");
            const reservation = findRequest(queue, requestId, key, "队列");
            return {
                key,
                requestId,
                depends,
                plannedModel: read(row, "model", "最终分工模型", isString),
                proposedModel: proposedModels.get(key) ?? null,
                queue: select(reservation, "队列", {
                    node: isIdentifier, model: isString, state: isString,
                    queued_at: isTime, admitted_at: isTime,
                }),
                job: copyJob(job),
                handoff: copyHandoff(handoffs, requestId, depends),
                changes: read(changes, key, "分支最终改动", isArray).map(change => select(change, "最终改动", {
                    path: isString, after: isDigest,
                })),
            };
        });

        return { parallel, decision, branches };
    }

    window.ExecutionTrace = { build };
})();
