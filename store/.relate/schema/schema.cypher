CREATE RANGE INDEX `artifact_id` FOR (n:`Artifact`) ON (n.`id`);
CREATE RANGE INDEX `contest_id` FOR (n:`Contest`) ON (n.`id`);
CREATE RANGE INDEX `entry_id` FOR (n:`Entry`) ON (n.`id`);
CREATE RANGE INDEX `rule_id` FOR (n:`Rule`) ON (n.`id`);
CREATE RANGE INDEX `work_id` FOR (n:`Work`) ON (n.`id`);
