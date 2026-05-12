"""
KTO (Kahneman-Tversky Optimization) 训练示例代码
============================================

论文: "KTO: Model Alignment as Prospect Theoretic Optimization" (Ethayarajh et al., 2024)
链接: https://arxiv.org/abs/2402.01306

核心思想:
  - 不需要成对偏好数据 (chosen/rejected)，只需要每个样本有一个"好/坏"标签
  - 基于 Kahneman-Tversky 前景理论设计损失函数
  - 比 DPO 更实用：实际场景中收集单样本标签比收集成对偏好容易得多

KTO Loss:
  - 好样本 (desirable):  L = 1 - σ(β * (log π(y|x)/π_ref(y|x) - z_ref))
  - 坏样本 (undesirable): L = 1 - σ(β * (z_ref - log π(y|x)/π_ref(y|x)))

  其中 z_ref = KL(π || π_ref) 是参考点，σ 是 sigmoid 函数

本示例包含:
  1. 一个极简 Transformer decoder (用于演示)
  2. KTO 损失函数的完整实现
  3. 模拟数据生成
  4. 训练循环 + 评估
  5. 推理 demo
"""

import math
import torch
import torch.nn as nn
import torch.nn.functional as F
from torch.utils.data import Dataset, DataLoader
from dataclasses import dataclass
from typing import Optional, List, Tuple
import numpy as np


# ============================================================
# 1. 极简 Transformer Decoder (GPT-2 style)
# ============================================================

@dataclass
class ModelConfig:
    vocab_size: int = 50257
    n_embd: int = 128
    n_head: int = 4
    n_layer: int = 4
    block_size: int = 128
    dropout: float = 0.1


class CausalSelfAttention(nn.Module):
    """单头因果自注意力 (简化版，用单头避免复杂拆分)"""
    def __init__(self, config: ModelConfig):
        super().__init__()
        assert config.n_embd % config.n_head == 0
        self.n_head = config.n_head
        self.head_dim = config.n_embd // config.n_head

        self.c_attn = nn.Linear(config.n_embd, 3 * config.n_embd)
        self.c_proj = nn.Linear(config.n_embd, config.n_embd)
        self.attn_dropout = nn.Dropout(config.dropout)
        self.resid_dropout = nn.Dropout(config.dropout)

        # causal mask
        self.register_buffer(
            "bias",
            torch.tril(torch.ones(config.block_size, config.block_size)).view(
                1, 1, config.block_size, config.block_size
            ),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        B, T, C = x.shape
        q, k, v = self.c_attn(x).chunk(3, dim=2)

        q = q.view(B, T, self.n_head, self.head_dim).transpose(1, 2)
        k = k.view(B, T, self.n_head, self.head_dim).transpose(1, 2)
        v = v.view(B, T, self.n_head, self.head_dim).transpose(1, 2)

        att = (q @ k.transpose(-2, -1)) * (1.0 / math.sqrt(self.head_dim))
        att = att.masked_fill(self.bias[:, :, :T, :T] == 0, float('-inf'))
        att = F.softmax(att, dim=-1)
        att = self.attn_dropout(att)

        y = (att @ v).transpose(1, 2).contiguous().view(B, T, C)
        y = self.resid_dropout(self.c_proj(y))
        return y


class MLP(nn.Module):
    def __init__(self, config: ModelConfig):
        super().__init__()
        self.c_fc = nn.Linear(config.n_embd, 4 * config.n_embd)
        self.gelu = nn.GELU(approximate='tanh')
        self.c_proj = nn.Linear(4 * config.n_embd, config.n_embd)
        self.dropout = nn.Dropout(config.dropout)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        x = self.c_fc(x)
        x = self.gelu(x)
        x = self.c_proj(x)
        x = self.dropout(x)
        return x


class TransformerBlock(nn.Module):
    def __init__(self, config: ModelConfig):
        super().__init__()
        self.ln_1 = nn.LayerNorm(config.n_embd)
        self.attn = CausalSelfAttention(config)
        self.ln_2 = nn.LayerNorm(config.n_embd)
        self.mlp = MLP(config)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        x = x + self.attn(self.ln_1(x))
        x = x + self.mlp(self.ln_2(x))
        return x


class GPT(nn.Module):
    """极简 GPT decoder，用于演示 KTO 训练"""

    def __init__(self, config: ModelConfig):
        super().__init__()
        self.config = config

        self.transformer = nn.ModuleDict(dict(
            wte=nn.Embedding(config.vocab_size, config.n_embd),
            wpe=nn.Embedding(config.block_size, config.n_embd),
            drop=nn.Dropout(config.dropout),
            h=nn.ModuleList([TransformerBlock(config) for _ in range(config.n_layer)]),
            ln_f=nn.LayerNorm(config.n_embd),
        ))
        self.lm_head = nn.Linear(config.n_embd, config.vocab_size, bias=False)

        # 权重绑定 (tie weights)
        self.transformer.wte.weight = self.lm_head.weight

        self.apply(self._init_weights)

    def _init_weights(self, module):
        if isinstance(module, nn.Linear):
            torch.nn.init.normal_(module.weight, mean=0.0, std=0.02)
            if module.bias is not None:
                torch.nn.init.zeros_(module.bias)
        elif isinstance(module, nn.Embedding):
            torch.nn.init.normal_(module.weight, mean=0.0, std=0.02)
        elif isinstance(module, nn.LayerNorm):
            torch.nn.init.zeros_(module.bias)
            torch.nn.init.ones_(module.weight)

    def forward(
        self,
        input_ids: torch.Tensor,
        attention_mask: Optional[torch.Tensor] = None,
    ) -> Tuple[torch.Tensor, torch.Tensor]:
        """
        Returns:
          logits: (B, T, vocab_size)
          hidden_states: (B, T, n_embd)
        """
        B, T = input_ids.shape
        assert T <= self.config.block_size, f"Cannot forward, seq len {T} > block size {self.config.block_size}"

        pos = torch.arange(0, T, dtype=torch.long, device=input_ids.device).unsqueeze(0)
        tok_emb = self.transformer.wte(input_ids)
        pos_emb = self.transformer.wpe(pos)
        x = self.transformer.drop(tok_emb + pos_emb)

        for block in self.transformer.h:
            x = block(x)

        x = self.transformer.ln_f(x)
        logits = self.lm_head(x)
        return logits, x

    @torch.no_grad()
    def generate(
        self,
        input_ids: torch.Tensor,
        max_new_tokens: int = 20,
        temperature: float = 1.0,
        top_k: Optional[int] = None,
    ) -> torch.Tensor:
        """简易自回归生成"""
        for _ in range(max_new_tokens):
            # 截断到 block_size
            idx_cond = input_ids[:, -self.config.block_size:]
            logits, _ = self(idx_cond)
            logits = logits[:, -1, :] / temperature

            if top_k is not None:
                v, _ = torch.topk(logits, min(top_k, logits.size(-1)))
                logits[logits < v[:, [-1]]] = -float('Inf')

            probs = F.softmax(logits, dim=-1)
            next_token = torch.multinomial(probs, num_samples=1)
            input_ids = torch.cat([input_ids, next_token], dim=1)

        return input_ids


# ============================================================
# 2. KTO 损失函数实现
# ============================================================

def kto_loss(
    policy_chosen_logps: torch.Tensor,      # (B,) 好样本的 log π(y|x)
    policy_rejected_logps: torch.Tensor,     # (B,) 坏样本的 log π(y|x)
    ref_chosen_logps: torch.Tensor,          # (B,) 好样本的 log π_ref(y|x)
    ref_rejected_logps: torch.Tensor,        # (B,) 坏样本的 log π_ref(y|x)
    beta: float = 0.1,                       # 温度参数
    des_ratio: float = 0.5,                  # 好样本占比 (用于计算 z_ref)
) -> Tuple[torch.Tensor, dict]:
    """
    KTO 损失函数 (完整实现)

    公式:
       对于好样本 (desirable):
           L(x,y) = 1 - σ(β * (log π(y|x)/π_ref(y|x) - z_ref))

       对于坏样本 (undesirable):
           L(x,y) = 1 - σ(β * (z_ref - log π(y|x)/π_ref(y|x)))

    其中:
       z_ref = KL(π || π_ref) 用 batch 内所有样本的 log-ratio 均值近似
       σ = sigmoid 函数

    Args:
        policy_chosen_logps:  好样本在 policy model 下的 log-prob
        policy_rejected_logps: 坏样本在 policy model 下的 log-prob
        ref_chosen_logps:     好样本在 reference model 下的 log-prob
        ref_rejected_logps:   坏样本在 reference model 下的 log-prob
        beta: 控制 KL 惩罚强度的温度参数
        des_ratio: 好样本在 batch 中的占比 (默认 0.5)

    Returns:
        loss: 标量损失
        info: 包含各项指标的字典
    """
    # 计算每个样本的 log-ratio: log π(y|x) - log π_ref(y|x)
    chosen_logratios = policy_chosen_logps - ref_chosen_logps   # (n_des,)
    rejected_logratios = policy_rejected_logps - ref_rejected_logps  # (n_undes,)

    all_logratios = torch.cat([chosen_logratios, rejected_logratios], dim=0)  # (B,)

    # 计算参考点 z_ref = KL(π || π_ref) 的估计
    # 论文中使用 batch 内所有样本 log-ratio 的均值作为参考点
    # 注意: 这里使用 detach() 防止梯度流经 z_ref
    z_ref = all_logratios.mean().detach()

    # 好样本的损失: 希望 log-ratio 比 z_ref 大
    # loss_des = 1 - σ(β * (logratio - z_ref))
    if len(chosen_logratios) > 0:
        chosen_losses = 1.0 - F.sigmoid(beta * (chosen_logratios - z_ref))
    else:
        chosen_losses = torch.tensor(0.0, device=policy_chosen_logps.device)

    # 坏样本的损失: 希望 log-ratio 比 z_ref 小
    # loss_undes = 1 - σ(β * (z_ref - logratio))
    if len(rejected_logratios) > 0:
        rejected_losses = 1.0 - F.sigmoid(beta * (z_ref - rejected_logratios))
    else:
        rejected_losses = torch.tensor(0.0, device=policy_rejected_logps.device)

    # 总损失 = 好样本平均损失 + 坏样本平均损失
    chosen_loss = chosen_losses.mean() if len(chosen_logratios) > 0 else 0.0
    rejected_loss = rejected_losses.mean() if len(rejected_logratios) > 0 else 0.0
    loss = chosen_loss + rejected_loss

    info = {
        "loss": loss.item(),
        "chosen_loss": chosen_loss.item() if isinstance(chosen_loss, torch.Tensor) else chosen_loss,
        "rejected_loss": rejected_loss.item() if isinstance(rejected_loss, torch.Tensor) else rejected_loss,
        "z_ref": z_ref.item(),
        "avg_chosen_logratio": chosen_logratios.mean().item() if len(chosen_logratios) > 0 else 0.0,
        "avg_rejected_logratio": rejected_logratios.mean().item() if len(rejected_logratios) > 0 else 0.0,
    }

    return loss, info


def compute_log_probs(
    model: nn.Module,
    input_ids: torch.Tensor,
    attention_mask: torch.Tensor,
) -> torch.Tensor:
    """
    计算序列的 log-probability (每个 token 的对数概率之和)

    Args:
        model: policy 或 reference model
        input_ids: (B, T)
        attention_mask: (B, T)

    Returns:
        log_probs: (B,) 每个序列的 log-prob 总和
    """
    logits, _ = model(input_ids)  # (B, T, V)
    log_probs = F.log_softmax(logits, dim=-1)  # (B, T, V)

    # 取每个位置实际 token 的 log-prob
    # shift: 用 input_ids[:, 1:] 作为 target
    target_ids = input_ids[:, 1:].unsqueeze(-1)  # (B, T-1, 1)
    per_token_logps = log_probs[:, :-1, :].gather(2, target_ids).squeeze(-1)  # (B, T-1)

    # 用 attention_mask 做 masking (shift 后 mask 也从第2个位置开始)
    mask = attention_mask[:, 1:]  # (B, T-1)
    per_token_logps = per_token_logps * mask

    # 每个序列的 log-prob 总和
    log_probs_sum = per_token_logps.sum(dim=1)  # (B,)
    return log_probs_sum


# ============================================================
# 3. 模拟数据生成
# ============================================================

class SimulatedKTODataset(Dataset):
    """
    模拟 KTO 训练数据。
    每个样本包含:
      - input_ids: tokenized 序列
      - attention_mask: attention mask
      - label: 1 (好) 或 0 (坏)

    我们用随机 token 模拟，真实场景中应使用真实文本。
    """

    def __init__(
        self,
        vocab_size: int,
        seq_len: int,
        num_samples: int,
        des_ratio: float = 0.5,
        seed: int = 42,
    ):
        self.vocab_size = vocab_size
        self.seq_len = seq_len
        self.num_samples = num_samples
        self.des_ratio = des_ratio

        rng = np.random.RandomState(seed)

        # 生成随机 token 序列
        self.input_ids = rng.randint(0, vocab_size, size=(num_samples, seq_len))
        self.attention_mask = np.ones((num_samples, seq_len), dtype=np.int64)
        self.labels = rng.binomial(1, des_ratio, size=num_samples).astype(np.int64)

    def __len__(self):
        return self.num_samples

    def __getitem__(self, idx):
        return {
            "input_ids": torch.tensor(self.input_ids[idx], dtype=torch.long),
            "attention_mask": torch.tensor(self.attention_mask[idx], dtype=torch.long),
            "label": torch.tensor(self.labels[idx], dtype=torch.long),
        }


def collate_kto(batch: List[dict]) -> dict:
    """KTO 数据 collate 函数：将好样本和坏样本分开"""
    input_ids = torch.stack([item["input_ids"] for item in batch])
    attention_mask = torch.stack([item["attention_mask"] for item in batch])
    labels = torch.stack([item["label"] for item in batch])

    # 分离好样本和坏样本
    chosen_mask = labels == 1
    rejected_mask = labels == 0

    return {
        "input_ids": input_ids,
        "attention_mask": attention_mask,
        "labels": labels,
        "chosen_mask": chosen_mask,
        "rejected_mask": rejected_mask,
    }


# ============================================================
# 4. KTO Trainer
# ============================================================

class KTOTrainer:
    """
    KTO 训练器

    训练流程:
      1. 每个 batch: 前向 policy model 和 reference model，计算 log-probs
      2. 按好/坏标签分组
      3. 计算 KTO loss
      4. 反向传播更新 policy model (reference model 冻结)
    """

    def __init__(
        self,
        policy_model: nn.Module,
        ref_model: nn.Module,
        optimizer: torch.optim.Optimizer,
        beta: float = 0.1,
        device: str = "cpu",
    ):
        self.policy_model = policy_model.to(device)
        self.ref_model = ref_model.to(device)
        self.optimizer = optimizer
        self.beta = beta
        self.device = device

        # 冻结 reference model
        for param in self.ref_model.parameters():
            param.requires_grad = False
        self.ref_model.eval()

    def train_step(self, batch: dict) -> dict:
        """单步训练"""
        input_ids = batch["input_ids"].to(self.device)
        attention_mask = batch["attention_mask"].to(self.device)
        chosen_mask = batch["chosen_mask"].to(self.device)
        rejected_mask = batch["rejected_mask"].to(self.device)

        # 前向 policy model
        policy_logps = compute_log_probs(self.policy_model, input_ids, attention_mask)

        # 前向 reference model (无梯度)
        with torch.no_grad():
            ref_logps = compute_log_probs(self.ref_model, input_ids, attention_mask)

        # 按好/坏样本分离 log-probs
        policy_chosen_logps = policy_logps[chosen_mask]
        policy_rejected_logps = policy_logps[rejected_mask]
        ref_chosen_logps = ref_logps[chosen_mask]
        ref_rejected_logps = ref_logps[rejected_mask]

        # 计算 KTO loss
        loss, info = kto_loss(
            policy_chosen_logps=policy_chosen_logps,
            policy_rejected_logps=policy_rejected_logps,
            ref_chosen_logps=ref_chosen_logps,
            ref_rejected_logps=ref_rejected_logps,
            beta=self.beta,
            des_ratio=chosen_mask.float().mean().item(),
        )

        # 反向传播
        self.optimizer.zero_grad()
        loss.backward()
        torch.nn.utils.clip_grad_norm_(self.policy_model.parameters(), max_norm=1.0)
        self.optimizer.step()

        return info

    @torch.no_grad()
    def evaluate(self, dataloader: DataLoader, num_batches: int = 5) -> dict:
        """评估：计算平均 loss 和 log-ratio 分离度"""
        self.policy_model.eval()
        total_info = {"loss": 0.0, "chosen_loss": 0.0, "rejected_loss": 0.0}
        n = 0

        for batch in dataloader:
            if n >= num_batches:
                break

            input_ids = batch["input_ids"].to(self.device)
            attention_mask = batch["attention_mask"].to(self.device)
            chosen_mask = batch["chosen_mask"].to(self.device)
            rejected_mask = batch["rejected_mask"].to(self.device)

            policy_logps = compute_log_probs(self.policy_model, input_ids, attention_mask)
            ref_logps = compute_log_probs(self.ref_model, input_ids, attention_mask)

            policy_chosen_logps = policy_logps[chosen_mask]
            policy_rejected_logps = policy_logps[rejected_mask]
            ref_chosen_logps = ref_logps[chosen_mask]
            ref_rejected_logps = ref_logps[rejected_mask]

            loss, info = kto_loss(
                policy_chosen_logps=policy_chosen_logps,
                policy_rejected_logps=policy_rejected_logps,
                ref_chosen_logps=ref_chosen_logps,
                ref_rejected_logps=ref_rejected_logps,
                beta=self.beta,
                des_ratio=chosen_mask.float().mean().item(),
            )

            for k in total_info:
                total_info[k] += info[k]
            n += 1

        self.policy_model.train()
        return {k: v / n for k, v in total_info.items()}


# ============================================================
# 5. 训练主流程
# ============================================================

def train_kto():
    """完整的 KTO 训练演示"""
    print("=" * 60)
    print("KTO (Kahneman-Tversky Optimization) 训练示例")
    print("=" * 60)

    # 超参数
    device = "cuda" if torch.cuda.is_available() else "cpu"
    print(f"\n[设备] {device}")

    vocab_size = 1000   # 小词表加速演示
    seq_len = 32
    batch_size = 16
    num_epochs = 5
    learning_rate = 5e-4
    beta = 0.1          # KTO 温度参数
    des_ratio = 0.5     # 好样本比例

    # 创建模型
    config = ModelConfig(
        vocab_size=vocab_size,
        n_embd=128,
        n_head=4,
        n_layer=4,
        block_size=seq_len,
    )

    # policy model (将被训练)
    policy_model = GPT(config)
    # reference model (冻结，与 policy 同初始化)
    ref_model = GPT(config)
    # 初始化时 ref_model 和 policy_model 权重相同
    ref_model.load_state_dict(policy_model.state_dict())

    print(f"\n[模型] 参数量: {sum(p.numel() for p in policy_model.parameters()):,}")

    # 创建数据集
    train_dataset = SimulatedKTODataset(
        vocab_size=vocab_size,
        seq_len=seq_len,
        num_samples=256,
        des_ratio=des_ratio,
        seed=42,
    )
    eval_dataset = SimulatedKTODataset(
        vocab_size=vocab_size,
        seq_len=seq_len,
        num_samples=64,
        des_ratio=des_ratio,
        seed=999,
    )

    train_loader = DataLoader(
        train_dataset,
        batch_size=batch_size,
        shuffle=True,
        collate_fn=collate_kto,
    )
    eval_loader = DataLoader(
        eval_dataset,
        batch_size=batch_size,
        shuffle=False,
        collate_fn=collate_kto,
    )

    print(f"[数据] 训练样本: {len(train_dataset)}, 评估样本: {len(eval_dataset)}")
    print(f"       好样本比例: {des_ratio}")

    # 优化器
    optimizer = torch.optim.AdamW(policy_model.parameters(), lr=learning_rate)

    # 训练器
    trainer = KTOTrainer(
        policy_model=policy_model,
        ref_model=ref_model,
        optimizer=optimizer,
        beta=beta,
        device=device,
    )

    # 训练循环
    print(f"\n{'='*60}")
    print("开始训练...")
    print(f"{'Epoch':>6} {'Step':>6} {'Loss':>10} {'ChosenLoss':>12} {'RejLoss':>12} {'z_ref':>10} {'ChosenΔ':>10} {'RejΔ':>10}")
    print("-" * 76)

    global_step = 0
    for epoch in range(num_epochs):
        for step, batch in enumerate(train_loader):
            info = trainer.train_step(batch)
            global_step += 1

            if global_step % 5 == 0:
                print(
                    f"{epoch+1:>6d} {global_step:>6d} "
                    f"{info['loss']:>10.4f} "
                    f"{info['chosen_loss']:>12.4f} "
                    f"{info['rejected_loss']:>12.4f} "
                    f"{info['z_ref']:>10.4f} "
                    f"{info['avg_chosen_logratio']:>10.4f} "
                    f"{info['avg_rejected_logratio']:>10.4f}"
                )

        # 每个 epoch 结束后评估
        eval_info = trainer.evaluate(eval_loader, num_batches=4)
        print(f"\n[Epoch {epoch+1} 评估] Loss: {eval_info['loss']:.4f}, "
              f"ChosenLoss: {eval_info['chosen_loss']:.4f}, "
              f"RejLoss: {eval_info['rejected_loss']:.4f}")
        print("-" * 76)

    print(f"\n{'='*60}")
    print("训练完成!")
    print(f"{'='*60}")

    # ============================================================
    # 6. 训练后分析
    # ============================================================

    print("\n" + "=" * 60)
    print("训练后分析: 好/坏样本的 log-ratio 分布")
    print("=" * 60)

    policy_model.eval()
    all_chosen_ratios = []
    all_rejected_ratios = []

    with torch.no_grad():
        for batch in eval_loader:
            input_ids = batch["input_ids"].to(device)
            attention_mask = batch["attention_mask"].to(device)
            chosen_mask = batch["chosen_mask"].to(device)
            rejected_mask = batch["rejected_mask"].to(device)

            policy_logps = compute_log_probs(policy_model, input_ids, attention_mask)
            ref_logps = compute_log_probs(ref_model, input_ids, attention_mask)

            logratios = policy_logps - ref_logps

            all_chosen_ratios.extend(logratios[chosen_mask].cpu().tolist())
            all_rejected_ratios.extend(logratios[rejected_mask].cpu().tolist())

    if all_chosen_ratios:
        print(f"  好样本 (n={len(all_chosen_ratios)}): "
              f"mean={np.mean(all_chosen_ratios):.4f}, "
              f"std={np.std(all_chosen_ratios):.4f}")
    if all_rejected_ratios:
        print(f"  坏样本 (n={len(all_rejected_ratios)}): "
              f"mean={np.mean(all_rejected_ratios):.4f}, "
              f"std={np.std(all_rejected_ratios):.4f}")

    if all_chosen_ratios and all_rejected_ratios:
        separation = np.mean(all_chosen_ratios) - np.mean(all_rejected_ratios)
        print(f"\n  好/坏样本 log-ratio 分离度: {separation:.4f}")
        if separation > 0:
            print("  ✅ KTO 成功将好样本的 log-ratio 推高，坏样本的 log-ratio 压低!")
        else:
            print("  ⚠️  分离度不够理想，可以尝试增大 beta 或增加训练 epoch")

    # ============================================================
    # 7. 推理演示
    # ============================================================

    print("\n" + "=" * 60)
    print("推理演示 (使用训练后的 policy model 生成)")
    print("=" * 60)

    prompt = torch.tensor([[1, 2, 3]], dtype=torch.long, device=device)
    output = policy_model.generate(
        prompt,
        max_new_tokens=10,
        temperature=0.8,
        top_k=40,
    )
    print(f"  输入 token ids: {prompt[0].tolist()}")
    print(f"  输出 token ids: {output[0].tolist()}")
    print()

    return policy_model, ref_model


# ============================================================
# 8. 使用 HuggingFace Transformers 的真实 KTO 训练示例 (注释版)
# ============================================================

def real_world_kto_example():
    """
    真实场景中，你会使用 HuggingFace Transformers + TRL 库。
    以下是伪代码示例:

    ```python
    from transformers import AutoModelForCausalLM, AutoTokenizer
    from datasets import Dataset
    import torch.nn.functional as F

    # 1. 加载模型
    model = AutoModelForCausalLM.from_pretrained("Qwen/Qwen2-0.5B")
    ref_model = AutoModelForCausalLM.from_pretrained("Qwen/Qwen2-0.5B")
    tokenizer = AutoTokenizer.from_pretrained("Qwen/Qwen2-0.5B")

    # 2. 准备数据 (CSV/JSON 格式)
    # 每条数据格式: {"prompt": "...", "response": "...", "label": 1 (好) / 0 (坏)}

    # 3. 训练循环 (核心逻辑)
    for batch in dataloader:
        # 前向 policy 和 reference
        policy_logps = compute_log_probs(model, batch["input_ids"], batch["attention_mask"])
        with torch.no_grad():
            ref_logps = compute_log_probs(ref_model, batch["input_ids"], batch["attention_mask"])

        # 分离好/坏样本
        chosen_logps = policy_logps[batch["label"] == 1]
        rejected_logps = policy_logps[batch["label"] == 0]
        ref_chosen_logps = ref_logps[batch["label"] == 1]
        ref_rejected_logps = ref_logps[batch["label"] == 0]

        # KTO loss
        loss, _ = kto_loss(chosen_logps, rejected_logps,
                          ref_chosen_logps, ref_rejected_logps, beta=0.1)
        loss.backward()
        optimizer.step()
    ```

    也可以直接用 TRL 库的 `KTOTrainer`:
    ```python
    from trl import KTOTrainer, KTOConfig

    training_args = KTOConfig(
        output_dir="./kto-output",
        per_device_train_batch_size=4,
        learning_rate=5e-6,
        beta=0.1,
    )
    trainer = KTOTrainer(
        model=model,
        ref_model=ref_model,
        args=training_args,
        train_dataset=dataset,
        tokenizer=tokenizer,
    )
    trainer.train()
    ```
    """
    pass


# ============================================================
# 入口
# ============================================================

if __name__ == "__main__":
    train_kto()