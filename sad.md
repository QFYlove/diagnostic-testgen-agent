毕业设计（论文）基本内容和要求：本课题面向软件单元测试自动化生成，研究代码智能体在测试生成中的应用，结合变异测试反馈探索测试用例优化方法，设计并实现基于代码智能体的测试生成工具。要求完成相关文献调研、方法研究、工具设计与实现，选取适当的开源软件项目开展实验，分析所提出方法与工具的有效性，完成毕业设计论文及相关文档。毕业设计（论文）重点研究的问题：1．基于代码智能体的单元测试生成。研究代码智能体在单元测试生成中的应用方法，提高测试生成的自动化程度与测试用例质量。2．变异测试反馈驱动的测试优化。研究利用变异测试结果评估和改进测试用例的方法，提高测试用例的缺陷检测能力。3．测试生成工具的设计与实现。研究相关方法的集成与实现，形成可运行的工具，并通过实验分析其效果。毕业设计应完成的工作：1．查阅相关文献，了解代码智能体、自动化测试生成及变异测试的研究现状，明确研究目标，形成总体方案。2．研究基于代码智能体的测试生成方法及变异测试反馈驱动的测试优化方法。3．设计并实现测试生成工具，完成主要功能的开发与调试。4．选取适当的开源软件项目开展实验，评估工具的有效性，整理并分析实验结果。5．整理研究成果，完成毕业设计论文及相关文档，提交工具源代码，完成毕业设计答辩。参考资料推荐：[1] SHANG Y, ZHANG Q, ZHAN Z, et al. TestAgent: A Multi-Agent LLM Framework for Repository-Level Unit Test Generation[C]//Proceedings of the 34th ACM International Conference on the Foundations of Software Engineering. New York: ACM, 2026: 242-246. DOI: 10.1145/3803437.3806428.[2] JAIN K, LE GOUES C. TestForge: Feedback-Driven, Agentic Test Suite Generation[EB/OL]. (2025-03-18)[2026-11-29]. https://arxiv.org/abs/2503.14713.[3] MORADI DAKHEL A, NIKANJAM A, MAJDINASAB V, et al. Effective test generation using pre-trained Large Language Models and mutation testing[J]. Information and Software Technology, 2024, 171: 107468. DOI: 10.1016/j.infsof.2024.107468.[4] WANG G, XU Q, BRIAND L, et al. Mutation-Guided Unit Test Generation with a Large Language Model[J]. IEEE Transactions on Software Engineering, 2026, 52(5): 1657-1671. DOI: 10.1109/TSE.2026.3682975.[5] HARMAN M, RITCHEY J, HARPER I, et al. Mutation-Guided LLM-based Test Generation at Meta[C]//Proceedings of the 33rd ACM International Conference on the Foundations of Software Engineering. New York: ACM, 2025: 180-191. DOI: 10.1145/3696630.3728544.
北京交通大学毕业设计（论文）                           任务书[6] CHEN Y, HU Z, ZHI C, et al. ChatUniTest: A Framework for LLM-Based Test Generation[C]//Companion Proceedings of the 32nd ACM International Conference on the Foundations of Software Engineering. New York: ACM, 2024: 572-576. DOI: 10.1145/3663529.3663801.[7] AMMANN P, OFFUTT J. 软件测试基础（原书第2版）[M]. 北京: 机械工业出版社, 2018.其他要说明的问题：具体技术路线和实验方案在指导教师指导下，结合研究进展确定和完善。研究过程中应规范引用相关资料，真实记录实验过程与结果。在完成毕业设计要求的基础上，结合研究进展凝练学术成果，开展学术论文撰写与投稿，以 EI 检索为目标，条件允许时争取向 CCF B/C 类相关会议或期刊投稿。

课题简介	软件测试是保障软件质量的重要手段。近年来，大语言模型在自动化测试生成领域展现出良好的应用潜力，但生成的测试用例往往存在断言不足、缺陷检测能力有限等问题。变异测试（Mutation Testing）通过向程序中注入人工缺陷并检查测试用例能否检测这些缺陷，能够有效评估测试用例的质量。如何利用变异测试结果指导代码智能体自动改进测试用例，是一个具有研究价值的问题。 本课题拟设计并实现一种基于变异测试反馈的代码智能体测试生成工具。首先，研究大语言模型驱动的代码智能体技术与变异测试的基本原理；其次，设计基于代码智能体的单元测试生成方法，利用大语言模型分析被测程序并自动生成测试用例；然后，构建变异测试反馈机制，通过分析存活变异体，指导智能体识别测试不足并迭代生成新的测试用例；最后，开发集测试生成、变异分析、反馈优化和结果评估于一体的自动化工具，并通过开源软件项目验证其有效性。
研究重难点	（1）基于代码智能体的自动化测试生成。研究大语言模型驱动的代码智能体技术，设计自动化测试生成流程，使智能体能够理解被测代码、调用测试工具，并生成可执行的单元测试。 （2）变异测试反馈驱动的测试优化。研究变异测试技术，分析存活变异体及其对应的代码修改，设计反馈机制，指导智能体生成能够检测存活变异体的新测试用例，提高测试质量。 （3）自动化测试工具的设计与实现。设计并实现集代码分析、测试用例生成、变异测试执行和测试用例迭代优化于一体的自动化工具，通过实验评估工具在测试覆盖率、变异得分及运行开销等方面的表现。
任务书	
毕业设计（论文）基本内容和要求	
本课题面向开源软件项目，设计并实现一种基于变异测试反馈的代码智能体单元测试生成工具。智能体读取被测代码及相关项目上下文，调用构建和测试工具，生成可在原程序上通过的单元测试。随后，工具执行变异测试，提取存活变异体的位置、代码改动及相关覆盖信息，引导智能体补充测试输入、边界场景和断言，并通过多轮执行验证新增测试的效果。在代表性开源项目上开展实验，评估变异测试反馈对测试覆盖率、变异得分和生成开销的影响。

毕业设计（论文）重点研究的问题	
1. 代码智能体驱动的测试生成。 如何选取与被测代码有关的项目上下文，并利用构建和执行反馈，生成符合项目约定、能够稳定运行的单元测试？
2. 变异测试反馈驱动的测试改进。 如何利用存活变异体的代码改动和覆盖信息，判断测试不足主要来自目标路径未覆盖，还是执行后缺少有效断言，并据此生成有针对性的测试？
3. 迭代改进的效果与开销。 在相同模型和生成预算下，引入变异反馈能否提高变异得分？增益在多轮迭代中如何变化，需要付出多少模型调用和测试执行开销？

毕业设计（论文）应完成的工作	
1. 调研基于大语言模型的单元测试生成、代码智能体和变异测试方法，选定一种编程语言及其测试框架、变异测试工具和实验项目。
2. 实现代码智能体的单元测试生成流程，支持读取被测代码和已有测试、生成新增用例、调用测试工具及根据执行结果修正用例。
3. 实现变异测试反馈模块，提取存活变异体的信息，驱动智能体迭代补充测试输入和断言。验证新增测试在原程序上通过，并检查其能否检测目标变异体。
4. 在选定的开源项目上进行对比实验。以使用相同模型、保留常规执行反馈但不提供变异信息的生成流程为基线，在统一的变异体集合上比较测试通过率、行与分支覆盖率、变异得分和运行开销，并分析典型成功与失败案例。
5. 提交工具源代码、使用说明、代表性测试用例、可复现实验记录及毕业论文。

参考资料推荐	
[1] Dakhel et al. Effective Test Generation Using Pre-trained Large Language Models and Mutation Testing. Information and Software Technology, 2024（MuTAP）。 sciencedirect.com
[2] Wang G., et al. Mutation-Guided Unit Test Generation With a Large Language Model. IEEE Transactions on Software Engineering, 2026（MUTGEN）。 ASE 2026
[3] Chang P., et al. Test vs Mutant: Adversarial LLM Agents for Robust Unit Test Generation. ISSTA, 2026（AdverTest）

其他要说明的问题	
可复用现有的单元测试框架和变异测试工具，重点实现代码智能体与变异反馈的集成。实验应统一变异得分的计算口径，记录无法构建、执行超时及已确认的等价变异体的处理方式。项目和模块的数量可根据变异分析耗时与模型调用成本确定。



口述：
“基于代码智能体的测试工具，目的是做一个把这个项目仓库给到这个Agent，然后Agent的任务很单一，就是去通过根据我的要求去进行一些测试，去测试这个网站的各种系统性测试吧，然后找到bug可以算到一个小的结果，是这样做全面的输入测试吧，然后这个项目大概就是做一个Agent，嗯，可能会涉及到一些提示词工程对”